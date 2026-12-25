#!/usr/bin/env python3
"""Calibrated InferSSD probes: short, 8k integrity, large fill with progress."""
from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request


def http_json(url, method="GET", body=None, timeout=600):
    data = None if body is None else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode()
            return resp.status, json.loads(raw), time.perf_counter() - t0, None
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        try:
            payload = json.loads(raw)
        except Exception:  # noqa: BLE001 - defensive blind except is intentional
            payload = raw
        return e.code, payload, time.perf_counter() - t0, None
    except Exception as e:  # noqa: BLE001
        return 0, {"error": str(e)}, time.perf_counter() - t0, str(e)


def tokenize(base: str, content: str, timeout: float = 120):
    # Prefer /tokenize if present; else estimate via completion usage later.
    for path, body in (
        ("/tokenize", {"content": content}),
        ("/v1/tokenize", {"content": content}),
    ):
        status, payload, dt, _ = http_json(f"{base}{path}", "POST", body, timeout=timeout)
        if status == 200 and isinstance(payload, dict):
            tokens = payload.get("tokens") or payload.get("token_ids")
            if tokens is not None:
                return {"path": path, "status": status, "n_tokens": len(tokens), "elapsed_s": round(dt, 3)}
            if "n_tokens" in payload:
                return {"path": path, "status": status, "n_tokens": payload["n_tokens"], "elapsed_s": round(dt, 3)}
    return {"status": 0, "error": "tokenize unavailable"}


def build_prompt(target_chars: int) -> tuple[str, dict]:
    markers = {
        "marker_start": "MARKER_START_ALPHA_918273",
        "marker_mid": "MARKER_MID_BETA_564738",
        "marker_end": "MARKER_END_GAMMA_192837",
    }
    unit = "The quick brown fox jumps over the lazy dog. Fact block 42. "
    header = (
        "Remember these facts exactly.\n"
        f"IMPORTANT_START: {markers['marker_start']}\n"
    )
    mid = f"\nIMPORTANT_MID: {markers['marker_mid']}\n"
    footer = (
        f"IMPORTANT_END: {markers['marker_end']}\n"
        "Reply with exactly three lines:\n"
        "START=<start marker>\nMID=<mid marker>\nEND=<end marker>\n"
    )
    budget = max(0, target_chars - len(header) - len(mid) - len(footer))
    n_units = max(2, budget // len(unit))
    half = n_units // 2
    prompt = header + (unit * half) + mid + (unit * (n_units - half)) + footer
    return prompt, markers


def chat(base, messages, max_tokens, timeout):
    body = {
        "messages": messages,
        "temperature": 0,
        "max_tokens": max_tokens,
        "stream": False,
        # Qwen3.8 Flash Next defaults to heavy reasoning; disable for probes.
        "chat_template_kwargs": {"enable_thinking": False},
        "reasoning_effort": "low",
    }
    return http_json(f"{base}/v1/chat/completions", "POST", body, timeout=timeout)


def summarize_completion(status, payload, dt, markers=None):
    entry = {"status": status, "elapsed_s": round(dt, 3)}
    if not isinstance(payload, dict):
        entry["raw"] = str(payload)[:2000]
        return entry
    entry["usage"] = payload.get("usage")
    entry["timings"] = payload.get("timings")
    choice = (payload.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    content = msg.get("content") or ""
    reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
    entry["message_keys"] = sorted(msg.keys())
    entry["response_text"] = content[:2000]
    entry["reasoning_text"] = str(reasoning)[:2000]
    if markers:
        tu = f"{content}\n{reasoning}".upper()
        entry["integrity"] = {
            "start_ok": markers["marker_start"].upper() in tu,
            "mid_ok": markers["marker_mid"].upper() in tu,
            "end_ok": markers["marker_end"].upper() in tu,
        }
    if "error" in payload:
        entry["error"] = payload["error"]
    return entry


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8192")
    ap.add_argument("--out", required=True)
    ap.add_argument("--fill-chars", type=int, default=32000)
    ap.add_argument("--timeout", type=float, default=7200)
    ap.add_argument("--skip-long", action="store_true")
    args = ap.parse_args()
    base = args.base.rstrip("/")
    result: dict = {"base": base, "ts_start": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}

    for path in ("/health", "/props"):
        status, payload, dt, _ = http_json(f"{base}{path}", timeout=30)
        result[path] = {"status": status, "elapsed_s": round(dt, 3)}
        if path == "/props" and isinstance(payload, dict):
            result[path]["n_ctx"] = (payload.get("default_generation_settings") or {}).get("n_ctx")
            result[path]["model_path"] = payload.get("model_path")

    # Short
    status, payload, dt, err = chat(
        base,
        [{"role": "user", "content": "Reply with exactly: pong"}],
        32,
        min(600, args.timeout),
    )
    result["short"] = summarize_completion(status, payload, dt)
    if err:
        result["short"]["transport_error"] = err

    # Calibrate unit
    unit = "The quick brown fox jumps over the lazy dog. Fact block 42. "
    sample = unit * 200
    tok = tokenize(base, sample)
    result["tokenize_sample"] = tok
    chars_per_token = None
    if tok.get("n_tokens"):
        chars_per_token = len(sample) / tok["n_tokens"]
        result["chars_per_token_est"] = round(chars_per_token, 4)

    # ~8k integrity
    target_8k_chars = int(8000 * (chars_per_token or 4.0))
    prompt8, markers8 = build_prompt(target_8k_chars)
    result["integrity_8k"] = {
        "prompt_chars": len(prompt8),
        "target_tokens_est": 8000,
    }
    tok8 = tokenize(base, prompt8)
    result["integrity_8k"]["tokenize"] = tok8
    status, payload, dt, err = chat(
        base,
        [
            {"role": "system", "content": "Follow instructions precisely. Do not reason aloud; answer only."},
            {"role": "user", "content": prompt8},
        ],
        128,
        args.timeout,
    )
    result["integrity_8k"].update(summarize_completion(status, payload, dt, markers8))
    if err:
        result["integrity_8k"]["transport_error"] = err

    if not args.skip_long:
        promptL, markersL = build_prompt(args.fill_chars)
        result["long_fill"] = {
            "prompt_chars": len(promptL),
            "fill_chars_arg": args.fill_chars,
        }
        tokL = tokenize(base, promptL)
        result["long_fill"]["tokenize"] = tokL
        status, payload, dt, err = chat(
            base,
            [
                {"role": "system", "content": "Follow instructions precisely. Do not reason aloud; answer only."},
                {"role": "user", "content": promptL},
            ],
            128,
            args.timeout,
        )
        result["long_fill"].update(summarize_completion(status, payload, dt, markersL))
        if err:
            result["long_fill"]["transport_error"] = err

    result["ts_end"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2, default=str)
    summary = {
        "short_status": result["short"]["status"],
        "short_elapsed_s": result["short"].get("elapsed_s"),
        "short_usage": result["short"].get("usage"),
        "integrity_8k_status": result["integrity_8k"]["status"],
        "integrity_8k_usage": result["integrity_8k"].get("usage"),
        "integrity_8k_integrity": result["integrity_8k"].get("integrity"),
        "integrity_8k_elapsed_s": result["integrity_8k"].get("elapsed_s"),
        "n_ctx": result.get("/props", {}).get("n_ctx"),
    }
    if "long_fill" in result:
        summary.update({
            "long_status": result["long_fill"]["status"],
            "long_usage": result["long_fill"].get("usage"),
            "long_integrity": result["long_fill"].get("integrity"),
            "long_elapsed_s": result["long_fill"].get("elapsed_s"),
            "long_tokenize": result["long_fill"].get("tokenize"),
        })
    print(json.dumps(summary, indent=2))
    return 0 if result["short"]["status"] == 200 else 2


if __name__ == "__main__":
    raise SystemExit(main())
