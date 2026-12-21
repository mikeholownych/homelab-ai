"""Reject unsafe production worker overrides before changing GPU ownership."""

import re
from typing import Any


def _within(value: Any, limit: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value <= limit


def conflicting_gpu_ports(values: dict[str, Any]) -> list[int]:
    """Compare active llama ports with either instance-based or legacy Strata."""
    if not values.get("llama_cpp_container_enabled") or not values.get("strata_worker_enabled"):
        return []

    def ports(workers):
        return {int(w["port"]) for w in workers if w.get("enabled", True)
                and w.get("state", "started") not in ("stopped", "absent")}

    llama = values["llama_cpp_container_workers"].values()
    strata = values.get("strata_worker_instances") or values.get("strata_workers")
    return sorted(ports(llama) & ports(strata or [{"port": values.get("strata_worker_port", 8001)}]))


def valid_worker_limits(host: str, values: dict[str, Any]) -> bool:
    if host == "ai-5820-01":
        workers = values["llama_cpp_container_workers"]
        active = [w for w in workers.values() if w.get("state", "started") == "started"]
        if len(active) != 1:
            return False
        worker = active[0]
        if len(workers) != 1:
            # R4 borrows GPU zero only after retiring both production bindings.
            previous = workers.get("worker1", {})
            routes = values["orchestrator_gateway_workers"]
            if (
                len(workers) != 2
                or previous.get("state") != "stopped"
                or previous.get("worker_id") not in {"b0-live-ornith15-gpu0", "b0-live-minicpm5-gpu0"}
                or not any(
                    r["worker_id"] == previous["worker_id"]
                    and r.get("state") == "stopped"
                    for r in routes
                )
                or not any(
                    r["worker_id"] == worker["worker_id"]
                    and r.get("role") == "candidate"
                    for r in routes
                )
            ):
                return False
        args = worker.get("args", [])
        if (
            worker.get("gpu") != 0
            or worker.get("port") != 8002
            or worker.get("oneapi_device_selector") != "level_zero:0"
            or not _within(worker.get("context"), 131072)
            or {"ONEAPI_DEVICE_SELECTOR", "ZE_AFFINITY_MASK", "SYCL_DEVICE_FILTER"}
            & worker.get("env", {}).keys()
        ):
            return False
        overrides = {
            "-np",
            "--parallel",
            "-c",
            "--ctx-size",
            "-dev",
            "--device",
            "-sm",
            "--split-mode",
            "-mg",
            "--main-gpu",
        }
        if any(arg.split("=")[0] in overrides for arg in args[:-4]):
            return False
        if args[-4:-1] != ["--device", "SYCL0", "--parallel"] or args[-1] not in (
            "1",
            "2",
        ):
            return False
        identity, gpu, slots = worker["worker_id"], "0", int(args[-1])
        context = worker["context"] // slots
    elif host == "ai-ms-s1-max-01":
        if (
            values["hrx_loom_device"] != "amdgpu://?completion_spin_ns=4294967295"
            or not values["hrx_loom_exclusive"]
            or not _within(values["hrx_loom_memory_bytes"], 59055800320)
        ):
            return False
        identity, gpu, slots, context = (
            values["hrx_loom_worker_id"],
            "integrated-gpu-0",
            64,
            1048576,
        )
    else:
        return False

    routes = [
        r for r in values["orchestrator_gateway_workers"] if r["worker_id"] == identity
    ]
    return (
        len(routes) == 1
        and routes[0]["gpu_assignment"] == [gpu]
        and _within(routes[0]["max_concurrency"], slots)
        and _within(routes[0]["context_limit"], context)
    )


def pins_match_routes(pins: dict[str, str], routes: list[dict]) -> bool:
    """Never attribute a changed binary or model to stale qualification evidence."""
    if not pins:
        return True
    active = {r["worker_id"]: r for r in routes if r.get("state") != "stopped"}
    for key, value in pins.items():
        if key == "llama_cpp_container_digest":
            if (
                (active.get("b0-live-ornith15-gpu0") or active.get("b0-live-minicpm5-gpu0") or {})
                .get("runtime_image_digest") != value
            ):
                return False
        elif key == "strata_worker_cli_sha256":
            if (
                active.get("b0-live-strata-deep-worker", {}).get("runtime_image_digest")
                != "sha256:" + value
            ):
                return False
        elif key in {
            "hrx_loom_card_revision",
            "hrx_loom_checkpoint_revision",
            "hrx_loom_model_revision",
        }:
            revision = active.get("ms-s1-hrx-loom-qwen4", {}).get("revision", "")
            if f"-{key.split('_')[2]}-{value}-" not in f"-{revision}-":
                return False
        elif key in {
            "vllm_top_console_version",
            "vllm_top_console_commit",
            "vllm_top_console_sha256",
        }:
            # Console release pins are bound by the vllm_top_console role's
            # version and binary digest assertions, not by worker routes.
            pattern = {
                "vllm_top_console_version": r"[0-9]+\.[0-9]+\.[0-9]+",
                "vllm_top_console_commit": r"[0-9a-f]{40}",
                "vllm_top_console_sha256": r"[0-9a-f]{64}",
            }[key]
            if not isinstance(value, str) or not re.fullmatch(pattern, value):
                return False
            continue
        else:
            return False
    return True


def transfer_budget(now: int, deadline: int | None) -> int:
    """Allow one minute for remote async cleanup before ownership expires."""
    if deadline is None:
        return 1200
    remaining = int(deadline) - int(now) - 60
    if remaining <= 0:
        raise ValueError("Insufficient deployment lease remaining for GPU transfer")
    return min(1200, remaining)


class FilterModule:
    def filters(self) -> dict:
        return {
            "conflicting_gpu_ports": conflicting_gpu_ports,
            "transfer_budget": transfer_budget,
            "valid_worker_limits": valid_worker_limits,
            "pins_match_routes": pins_match_routes,
        }
