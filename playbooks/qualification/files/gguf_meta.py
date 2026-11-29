#!/usr/bin/env python3
"""Extract interesting GGUF KV metadata without materializing large arrays.

GGUF value types (ggml/gguf.h):
  0 u8, 1 i8, 2 u16, 3 i16, 4 u32, 5 i32, 6 f32,
  7 bool, 8 string, 9 array, 10 u64, 11 i64, 12 f64
"""
from __future__ import annotations

import json
import pathlib
import struct
import sys

TYPE_SIZE = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
WANT = (
    "context_length",
    "context",
    "rope",
    "yarn",
    "architecture",
    "block_count",
    "embedding_length",
    "attention.head",
    "expert",
    "general.architecture",
    "general.name",
    "general.basename",
    "general.finetune",
    "general.size_label",
    "general.file_type",
    "tokenizer.ggml.model",
    "tokenizer.ggml.pre",
)


def read_string(f):
    (n,) = struct.unpack("<Q", f.read(8))
    if n > 64 * 1024 * 1024:
        raise ValueError(f"string length unreasonable: {n}")
    return f.read(n).decode("utf-8", "replace")


def skip_string(f):
    (n,) = struct.unpack("<Q", f.read(8))
    if n > 64 * 1024 * 1024:
        raise ValueError(f"string length unreasonable: {n}")
    f.seek(n, 1)


def skip_val(f, t):
    if t in TYPE_SIZE:
        f.seek(TYPE_SIZE[t], 1)
        return
    if t == 8:  # string
        skip_string(f)
        return
    if t == 9:  # array
        (at,) = struct.unpack("<I", f.read(4))
        (n,) = struct.unpack("<Q", f.read(8))
        if at in TYPE_SIZE:
            f.seek(TYPE_SIZE[at] * n, 1)
        elif at == 8:
            for _ in range(n):
                skip_string(f)
        else:
            for _ in range(n):
                skip_val(f, at)
        return
    raise ValueError(f"unknown type {t}")


def read_val(f, t):
    if t == 0:
        return struct.unpack("<B", f.read(1))[0]
    if t == 1:
        return struct.unpack("<b", f.read(1))[0]
    if t == 2:
        return struct.unpack("<H", f.read(2))[0]
    if t == 3:
        return struct.unpack("<h", f.read(2))[0]
    if t == 4:
        return struct.unpack("<I", f.read(4))[0]
    if t == 5:
        return struct.unpack("<i", f.read(4))[0]
    if t == 6:
        return struct.unpack("<f", f.read(4))[0]
    if t == 7:
        return struct.unpack("?", f.read(1))[0]
    if t == 8:
        return read_string(f)
    if t == 9:
        (at,) = struct.unpack("<I", f.read(4))
        (n,) = struct.unpack("<Q", f.read(8))
        if at in TYPE_SIZE:
            f.seek(TYPE_SIZE[at] * n, 1)
        elif at == 8:
            for _ in range(n):
                skip_string(f)
        else:
            for _ in range(n):
                skip_val(f, at)
        return {"type": at, "len": n, "omitted": True}
    if t == 10:
        return struct.unpack("<Q", f.read(8))[0]
    if t == 11:
        return struct.unpack("<q", f.read(8))[0]
    if t == 12:
        return struct.unpack("<d", f.read(8))[0]
    raise ValueError(f"unknown type {t}")


def read_gguf_meta(path: pathlib.Path) -> dict:
    meta = {"path": str(path), "size_bytes": path.stat().st_size}
    try:
        with path.open("rb") as f:
            if f.read(4) != b"GGUF":
                meta["error"] = "not_gguf"
                return meta
            version = struct.unpack("<I", f.read(4))[0]
            tensor_count, kv_count = struct.unpack("<QQ", f.read(16))
            meta["gguf_version"] = version
            meta["tensor_count"] = tensor_count
            meta["kv_count"] = kv_count
            interesting = {}
            for _ in range(kv_count):
                key = read_string(f)
                (vt,) = struct.unpack("<I", f.read(4))
                keep = any(s in key.lower() for s in WANT)
                if keep:
                    val = read_val(f, vt)
                    if isinstance(val, str) and len(val) > 240:
                        val = val[:240] + "…"
                    interesting[key] = val
                else:
                    skip_val(f, vt)
            meta["interesting_kv"] = interesting
    except Exception as exc:  # noqa: BLE001
        meta["error"] = str(exc)
    return meta


def main() -> int:
    root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/var/lib/local-ai/models")
    out = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "-")
    results = []
    if root.exists():
        for p in sorted(root.rglob("*.gguf")):
            results.append(read_gguf_meta(p))
    text = json.dumps(results, indent=2)
    if str(out) == "-":
        print(text)
    else:
        out.write_text(text)
        print(f"models={len(results)} out={out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
