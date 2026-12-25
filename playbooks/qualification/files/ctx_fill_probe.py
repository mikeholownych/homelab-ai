#!/usr/bin/env python3
"""Fill most of a llama-server context window and verify marker recall.

Calibrates filler length via the server's /tokenize endpoint so the request
lands just under n_ctx instead of overshooting from a fixed tokens/char guess.
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request


def http_json(url: str, method: str, body: dict | None, api_key: str | None, timeout: float):
    data = None if body is None else json.dumps(body).encode()
    headers = {}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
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


def tokenize(base: str, content: str, api_key: str | None, timeout: float = 120) -> int:
    status, payload, _ = http_json(
        f"{base}/tokenize",
        "POST",
        {"content": content},
        api_key,
        timeout,
    )
    if status != 200:
        raise RuntimeError(f"tokenize failed status={status} payload={payload}")
    tokens = payload.get("tokens")
    if isinstance(tokens, list):
        return len(tokens)
    if "tokens" in payload and isinstance(payload["tokens"], int):
        return payload["tokens"]
    raise RuntimeError(f"unexpected tokenize payload: {payload}")


def build_prompt(n_units: int, unit: str, markers: dict) -> str:
    half = max(1, n_units // 2)
    rest = max(1, n_units - half)
    return (
        "You are a careful assistant. Remember these facts exactly.\n"
        f"IMPORTANT_START: {markers['marker_start']}\n"
        f"{unit * half}"
        f"\nIMPORTANT_MID: {markers['marker_mid']}\n"
        f"{unit * rest}"
        f"IMPORTANT_END: {markers['marker_end']}\n"
        "At the end, reply with exactly three lines:\n"
        "START=<the start marker>\n"
        "MID=<the mid marker>\n"
        "END=<the end marker>\n"
        "Do not invent markers.\n"
    )


def calibrate(base: str, target_prompt_tokens: int, api_key: str | None) -> tuple[str, dict]:
    markers = {
        "marker_start": "MARKER_START_ALPHA_918273",
        "marker_mid": "MARKER_MID_BETA_564738",
        "marker_end": "MARKER_END_GAMMA_192837",
    }
    unit = "The quick brown fox jumps over the lazy dog. Fact block 42. "
    unit_tok = tokenize(base, unit, api_key)
    skeleton = build_prompt(2, unit, markers)
    # Approximate wrapper as skeleton minus 2 units.
    skeleton_tok = tokenize(base, skeleton, api_key)
    wrapper_tok = max(0, skeleton_tok - 2 * unit_tok)
    usable = max(2, target_prompt_tokens - wrapper_tok)
    n_units = max(2, usable // max(1, unit_tok))

    # Binary-search n_units so total tokens <= target (leave a few tokens slack).
    lo, hi = 2, n_units + 8
    best_n = 2
    best_prompt = build_prompt(best_n, unit, markers)
    best_tok = tokenize(base, best_prompt, api_key)
    # Cap binary search iterations; for large contexts tokenize full prompt each time.
    for _ in range(24):
        mid = (lo + hi) // 2
        prompt = build_prompt(mid, unit, markers)
        tok = tokenize(base, prompt, api_key, timeout=600)
        if tok <= target_prompt_tokens:
            best_n, best_prompt, best_tok = mid, prompt, tok
            lo = mid + 1
        else:
            hi = mid - 1
        if lo > hi:
            break

    meta = {
        **markers,
        "unit_tokens": unit_tok,
        "wrapper_tokens_est": wrapper_tok,
        "n_units": best_n,
        "prompt_tokens_tokenized": best_tok,
        "target_prompt_tokens": target_prompt_tokens,
    }
    return best_prompt, meta


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--target-tokens", type=int, required=True, help="Server n_ctx to fill against")
    ap.add_argument("--reserve-out", type=int, default=256)
    ap.add_argument("--model", default="")
    ap.add_argument("--api-key", default="")
    ap.add_argument("--timeout", type=float, default=7200)
    ap.add_argument("--out", default="-")
    ap.add_argument("--fill-ratio", type=float, default=0.90, help="Fraction of n_ctx for prompt")
    args = ap.parse_args()
    base = args.base.rstrip("/")
    api_key = args.api_key or None

    result: dict = {
        "base": base,
        "target_tokens": args.target_tokens,
        "reserve_out": args.reserve_out,
        "fill_ratio_requested": args.fill_ratio,
    }
    try:
        status, props, _ = http_json(f"{base}/props", "GET", None, api_key, 30)
        if status == 200 and isinstance(props, dict):
            result["props_n_ctx"] = (props.get("default_generation_settings") or {}).get("n_ctx")
            result["total_slots"] = props.get("total_slots")
            result["model_path"] = props.get("model_path")
        else:
            result["props_error"] = props
    except Exception as e:  # noqa: BLE001
        result["props_error"] = str(e)

    n_ctx = int(result.get("props_n_ctx") or args.target_tokens)
    # Prompt budget: leave reserve_out for completion and a small chat-template margin.
    template_margin = 64
    prompt_budget = min(
        int(n_ctx * args.fill_ratio),
        n_ctx - args.reserve_out - template_margin,
    )
    if prompt_budget < 512:
        result["error"] = f"prompt_budget too small: {prompt_budget}"
        text = json.dumps(result, indent=2)
        print(text)
        return 2

    try:
        prompt, meta = calibrate(base, prompt_budget, api_key)
    except Exception as e:  # noqa: BLE001
        result["calibrate_error"] = str(e)
        text = json.dumps(result, indent=2)
        print(text)
        return 2

    result["prompt_meta"] = meta
    result["prompt_chars"] = len(prompt)
    result["prompt_budget"] = prompt_budget

    body = {
        "messages": [
            {"role": "system", "content": "Follow instructions precisely."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0,
        "max_tokens": min(args.reserve_out, 128),
        "stream": False,
    }
    if args.model:
        body["model"] = args.model

    status, payload, dt = http_json(
        f"{base}/v1/chat/completions",
        "POST",
        body,
        api_key,
        args.timeout,
    )
    result["http_status"] = status
    result["elapsed_s"] = round(dt, 3)
    if isinstance(payload, dict):
        usage = payload.get("usage") or {}
        result["usage"] = usage
        choice = (payload.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        content = message.get("content") or choice.get("text") or ""
        reasoning = message.get("reasoning_content") or message.get("reasoning") or ""
        # Some templates put the visible answer only after reasoning; search both.
        msg = f"{content}\n{reasoning}"
        result["response_text"] = content[:2000]
        result["reasoning_text"] = str(reasoning)[:2000]
        result["message_keys"] = sorted(message.keys())
        text_u = msg.upper()
        result["integrity"] = {
            "start_ok": meta["marker_start"].upper() in text_u,
            "mid_ok": meta["marker_mid"].upper() in text_u,
            "end_ok": meta["marker_end"].upper() in text_u,
        }
        result["timings"] = payload.get("timings") or {}
        pt = usage.get("prompt_tokens")
        result["prompt_tokens"] = pt
        if pt is not None:
            result["fill_ratio_actual"] = round(pt / n_ctx, 4)
            result["near_target"] = pt >= int(n_ctx * 0.80)
            result["within_n_ctx"] = pt + usage.get("completion_tokens", 0) <= n_ctx
        if "error" in payload:
            result["error"] = payload["error"]
    else:
        result["raw"] = str(payload)[:2000]

    text = json.dumps(result, indent=2)
    if args.out != "-":
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
    print(text)
    return 0 if status == 200 else 2


if __name__ == "__main__":
    raise SystemExit(main())
