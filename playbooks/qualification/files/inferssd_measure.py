#!/usr/bin/env python3
"""Measure InferSSD OpenAI-compatible endpoint: short + long fills + integrity."""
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
            return resp.status, json.loads(raw), time.perf_counter() - t0
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        try:
            payload = json.loads(raw)
        except Exception:  # noqa: BLE001 - defensive blind except is intentional
            payload = raw
        return e.code, payload, time.perf_counter() - t0
    except Exception as e:  # noqa: BLE001
        return 0, {"error": str(e)}, time.perf_counter() - t0


def build_prompt(n_chars: int) -> tuple[str, dict]:
    markers = {
        "marker_start": "MARKER_START_ALPHA_918273",
        "marker_mid": "MARKER_MID_BETA_564738",
        "marker_end": "MARKER_END_GAMMA_192837",
    }
    unit = "The quick brown fox jumps over the lazy dog. Fact block 42. "
    # Rough char budget; server reports actual tokens.
    n_units = max(8, n_chars // len(unit))
    half = n_units // 2
    prompt = (
        "Remember these facts exactly.\n"
        f"IMPORTANT_START: {markers['marker_start']}\n"
        f"{unit * half}"
        f"\nIMPORTANT_MID: {markers['marker_mid']}\n"
        f"{unit * (n_units - half)}"
        f"IMPORTANT_END: {markers['marker_end']}\n"
        "Reply with exactly three lines:\n"
        "START=<start marker>\nMID=<mid marker>\nEND=<end marker>\n"
    )
    return prompt, markers


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8192")
    ap.add_argument("--out", required=True)
    ap.add_argument("--short-max-tokens", type=int, default=64)
    ap.add_argument("--fill-chars", type=int, default=200000)
    ap.add_argument("--fill-max-tokens", type=int, default=256)
    ap.add_argument("--timeout", type=float, default=7200)
    args = ap.parse_args()
    base = args.base.rstrip("/")
    result: dict = {"base": base}

    for path in ("/health", "/v1/models", "/props"):
        status, payload, dt = http_json(f"{base}{path}", timeout=30)
        result[path] = {"status": status, "elapsed_s": round(dt, 3), "payload": payload}

    # Short completion
    body = {
        "messages": [{"role": "user", "content": "Reply with exactly: pong"}],
        "temperature": 0,
        "max_tokens": args.short_max_tokens,
        "stream": False,
    }
    status, payload, dt = http_json(f"{base}/v1/chat/completions", "POST", body, timeout=args.timeout)
    result["short"] = {"status": status, "elapsed_s": round(dt, 3), "payload": payload}

    # Long fill + integrity
    prompt, markers = build_prompt(args.fill_chars)
    body = {
        "messages": [
            {"role": "system", "content": "Follow instructions precisely."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0,
        "max_tokens": args.fill_max_tokens,
        "stream": False,
    }
    status, payload, dt = http_json(f"{base}/v1/chat/completions", "POST", body, timeout=args.timeout)
    entry: dict = {
        "status": status,
        "elapsed_s": round(dt, 3),
        "prompt_chars": len(prompt),
        "markers": markers,
    }
    if isinstance(payload, dict):
        entry["usage"] = payload.get("usage")
        entry["timings"] = payload.get("timings")
        choice = (payload.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        content = msg.get("content") or ""
        reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
        text = f"{content}\n{reasoning}"
        entry["message_keys"] = sorted(msg.keys())
        entry["response_text"] = content[:1500]
        entry["reasoning_text"] = str(reasoning)[:1500]
        tu = text.upper()
        entry["integrity"] = {
            "start_ok": markers["marker_start"].upper() in tu,
            "mid_ok": markers["marker_mid"].upper() in tu,
            "end_ok": markers["marker_end"].upper() in tu,
        }
        if "error" in payload:
            entry["error"] = payload["error"]
    else:
        entry["raw"] = str(payload)[:2000]
    result["long_fill"] = entry

    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2, default=str)
    print(json.dumps({
        "short_status": result["short"]["status"],
        "long_status": result["long_fill"]["status"],
        "long_usage": result["long_fill"].get("usage"),
        "integrity": result["long_fill"].get("integrity"),
        "elapsed_s": result["long_fill"].get("elapsed_s"),
    }, indent=2))
    return 0 if result["short"]["status"] == 200 else 2


if __name__ == "__main__":
    raise SystemExit(main())
