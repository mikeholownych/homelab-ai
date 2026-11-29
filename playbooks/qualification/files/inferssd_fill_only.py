#!/usr/bin/env python3
"""Single integrity fill against InferSSD (no short/8k prelude)."""
from __future__ import annotations

import argparse
import json
import time
import urllib.request


def http(url, body=None, timeout=14400):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"} if body else {},
        method="POST" if body else "GET",
    )
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode()), time.perf_counter() - t0
    except Exception as e:  # noqa: BLE001
        return 0, {"error": str(e)}, time.perf_counter() - t0


def build_prompt(fill_chars: int):
    markers = {
        "s": "MARKER_START_ALPHA_918273",
        "m": "MARKER_MID_BETA_564738",
        "e": "MARKER_END_GAMMA_192837",
    }
    unit = "The quick brown fox jumps over the lazy dog. Fact block 42. "
    n = max(8, fill_chars // len(unit))
    half = n // 2
    prompt = (
        "Remember facts.\n"
        f"IMPORTANT_START: {markers['s']}\n"
        + unit * half
        + f"\nIMPORTANT_MID: {markers['m']}\n"
        + unit * (n - half)
        + f"IMPORTANT_END: {markers['e']}\n"
        "Reply with exactly three lines:\n"
        "START=<start marker>\nMID=<mid marker>\nEND=<end marker>\n"
    )
    return prompt, markers


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8192")
    ap.add_argument("--out", required=True)
    ap.add_argument("--target-tokens", type=int, default=30000)
    ap.add_argument("--chars-per-token", type=float, default=3.7488)
    ap.add_argument("--timeout", type=float, default=14400)
    args = ap.parse_args()
    base = args.base.rstrip("/")
    fill_chars = int(args.target_tokens * args.chars_per_token)
    prompt, markers = build_prompt(fill_chars)

    st, tok, dt = http(f"{base}/tokenize", {"content": prompt}, 120)
    n_tok = len(tok.get("tokens") or []) if isinstance(tok, dict) else None
    body = {
        "messages": [
            {"role": "system", "content": "Follow precisely. No reasoning aloud."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0,
        "max_tokens": 96,
        "stream": False,
        "chat_template_kwargs": {"enable_thinking": False},
        "reasoning_effort": "low",
    }
    st2, payload, dt2 = http(f"{base}/v1/chat/completions", body, args.timeout)
    out = {
        "tokenize_status": st,
        "tokenize_n": n_tok,
        "tokenize_elapsed_s": round(dt, 3),
        "status": st2,
        "elapsed_s": round(dt2, 3),
        "target_tokens": args.target_tokens,
        "prompt_chars": len(prompt),
    }
    if isinstance(payload, dict):
        out["usage"] = payload.get("usage")
        out["timings"] = payload.get("timings")
        out["error"] = payload.get("error")
        msg = (payload.get("choices") or [{}])[0].get("message") or {}
        content = msg.get("content") or ""
        reasoning = msg.get("reasoning_content") or ""
        text = f"{content}\n{reasoning}".upper()
        out["integrity"] = {k: markers[k].upper() in text for k in markers}
        out["response"] = content[:800]
        out["reasoning"] = str(reasoning)[:400]
    else:
        out["raw"] = str(payload)[:2000]

    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps({k: out[k] for k in out if k not in ("response", "reasoning", "raw")}, indent=2))
    if out.get("response"):
        print("response:", out["response"][:300])
    return 0 if st2 == 200 else 2


if __name__ == "__main__":
    raise SystemExit(main())
