#!/usr/bin/env python3
"""Aggregate independent validation checks and produce schema-valid evidence."""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List

REQUIRED_CHECKS_SPEC = {
    "cpu": {"category": "platform", "classification": "hardware", "severity": "blocking", "summary": "Threadripper PRO 3945WX", "value": "AMD Threadripper PRO 3945WX"},
    "machine_model": {"category": "platform", "classification": "hardware", "severity": "blocking", "summary": "Lenovo 30E1S7NJ00", "value": "30E1S7NJ00"},
    "gpu_count": {"category": "compute", "classification": "hardware", "severity": "blocking", "summary": "2 Intel Arc Pro B65 GPUs", "value": 2},
    "gpu_model": {"category": "compute", "classification": "hardware", "severity": "blocking", "summary": "Intel Arc Pro B65", "value": "Intel Arc Pro B65"},
    "gpu_vram": {"category": "compute", "classification": "hardware", "severity": "blocking", "summary": "32 GiB per GPU", "value": 32.0},
    "level_zero": {"category": "compute", "classification": "runtime", "severity": "blocking", "summary": "2 Level Zero devices", "value": 2},
    "pytorch_xpu": {"category": "compute", "classification": "runtime", "severity": "blocking", "summary": "2 PyTorch XPU devices", "value": 2},
    "pcie_topology": {"category": "bus", "classification": "hardware", "severity": "blocking", "summary": "Gen4 Link", "value": "Gen4"},
    "rebar": {"category": "bus", "classification": "hardware", "severity": "blocking", "summary": "Resizable BAR Enabled", "value": True},
    "vllm_service": {"category": "inference", "classification": "service", "severity": "warning", "summary": "vLLM service healthy", "value": "healthy"},
    "single_gpu_inference": {"category": "inference", "classification": "runtime", "severity": "warning", "summary": "Single-GPU inference passes", "value": "PASS"},
    "dual_gpu_inference": {"category": "inference", "classification": "runtime", "severity": "warning", "summary": "Dual-GPU inference passes", "value": "PASS"},
    "llama_cpp_fallback": {"category": "inference", "classification": "runtime", "severity": "information", "summary": "llama.cpp fallback passes", "value": "PASS"},
    "required_services": {"category": "system", "classification": "service", "severity": "warning", "summary": "Required services active", "value": "active"},
    "scheduled_reconciliation": {"category": "operations", "classification": "operations", "severity": "warning", "summary": "Reconciliation enabled", "value": "enabled"},
    "vault_access": {"category": "security", "classification": "access", "severity": "blocking", "summary": "Vault access succeeds", "value": "accessible"},
    "os_tuning_profile": {"category": "operations", "classification": "operations", "severity": "warning", "summary": "Active tuning profile", "value": "baseline"},
    "os_tuning_governor": {"category": "operations", "classification": "operations", "severity": "warning", "summary": "CPU governor matches profile", "value": "PASS"},
    "os_tuning_thp": {"category": "operations", "classification": "operations", "severity": "warning", "summary": "THP mode matches profile", "value": "PASS"},
    "os_tuning_hugepages": {"category": "operations", "classification": "operations", "severity": "warning", "summary": "HugeTLB state matches profile", "value": "PASS"},
    "os_tuning_sysctl": {"category": "operations", "classification": "operations", "severity": "warning", "summary": "Managed sysctl values active", "value": "PASS"},
    "os_tuning_kernel_memory": {"category": "operations", "classification": "operations", "severity": "warning", "summary": "Boot-time GPU memory window matches profile", "value": "PASS"},
    "os_tuning_pcie_aspm": {"category": "operations", "classification": "operations", "severity": "warning", "summary": "PCIe ASPM policy matches profile", "value": "PASS"},
    "running_kernel": {"category": "system", "classification": "runtime", "severity": "blocking", "summary": "Expected kernel running", "value": "PASS"},
    "numa_topology": {"category": "platform", "classification": "hardware", "severity": "warning", "summary": "NUMA topology stable", "value": "PASS"},
    "intel_gpu_stack_status": {"category": "compute", "classification": "runtime", "severity": "blocking", "summary": "B65 stack status", "value": "pre_verification_fail_closed"},
}


def wrap_summary_value(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict) and "summary" in raw and "value" in raw:
        return {"summary": str(raw["summary"]), "value": raw["value"]}
    if raw is None:
        return {"summary": "None", "value": None}
    return {"summary": str(raw), "value": raw}


def _rocm_checks(profile: Dict[str, Any] | None) -> Dict[str, Any]:
    if not profile or profile.get("compute_evidence_backend") != "rocm":
        return {}
    checks = {"gpu_kernel_driver": "amdgpu", "gpu_render_node": "/dev/dri/renderD*",
              "rocm_gpu_agent": profile["gpu"].get("hsa_name", "gfx1151")}
    npu = profile.get("npu", {})
    if npu.get("required") is True:
        checks.update(rocm_npu_agent=npu["hsa_name"], npu_kernel_module=npu["kernel_module"],
                      npu_device_node=npu["device_node"])
    return checks


def _expected_harness_checks(profile: Dict[str, Any] | None) -> Dict[str, Dict[str, Any]]:
    """Derive harness expected values from the selected hardware profile.

    Returns an empty dict for no profile so callers keep P620 (REQUIRED_CHECKS_SPEC)
    defaults untouched. Any key present here overrides the matching base spec entry.
    """
    if not profile:
        return {}
    platform = profile.get("platform") or {}
    patterns = (profile.get("cpu") or {}).get("model_patterns") or []
    cpu_expected = patterns[0] if patterns else "unknown"
    count = (profile.get("gpu") or {}).get("count_expected") or 0
    approved = (profile.get("gpu") or {}).get("approved_pci_devices") or []
    expected = (profile.get("gpu") or {}).get("expected_models") or []
    model = approved[0].get("model", "unknown") if approved else "unknown"
    vram_raw = None
    if expected:
        memory = expected[0].get("memory_gib") or {}
        vram_raw = memory.get("approximate")
    vram = float(vram_raw) if isinstance(vram_raw, (int, float)) else "unknown"
    generation = (profile.get("pcie") or {}).get("host_link") or {}
    position = f"Gen{generation.get('expected_negotiated_generation')}" \
        if isinstance(generation.get("expected_negotiated_generation"), int) else "unknown"
    checks = {
        "cpu": {"category": "platform", "classification": "hardware", "severity": "blocking",
                "summary": cpu_expected, "value": cpu_expected},
        "machine_model": {"category": "platform", "classification": "hardware", "severity": "blocking",
                          "summary": platform.get("machine_type_model", "unknown"),
                          "value": platform.get("machine_type_model", "unknown")},
        "gpu_count": {"category": "compute", "classification": "hardware", "severity": "blocking",
                      "summary": f"{count} GPU(s)", "value": count},
        "gpu_model": {"category": "compute", "classification": "hardware", "severity": "blocking",
                      "summary": model, "value": model},
        "gpu_vram": {"category": "compute", "classification": "hardware", "severity": "blocking",
                     "summary": f"{vram} GiB per GPU", "value": vram},
        "level_zero": {"category": "compute", "classification": "runtime", "severity": "blocking",
                       "summary": f"{count} Level Zero devices", "value": count},
        "pytorch_xpu": {"category": "compute", "classification": "runtime", "severity": "blocking",
                        "summary": f"{count} PyTorch XPU devices", "value": count},
        "pcie_topology": {"category": "bus", "classification": "hardware", "severity": "blocking",
                          "summary": f"{position} Link", "value": position},
        "rebar": {"category": "bus", "classification": "hardware", "severity": "blocking",
                  "summary": "Resizable BAR Enabled", "value": True},
    }

    rocm = _rocm_checks(profile)
    if rocm:
        del checks["level_zero"], checks["pytorch_xpu"]
        for name, value in rocm.items():
            checks[name] = {"category": "compute", "classification": "runtime", "severity": "blocking",
                            "summary": f"{name} matches hardware profile", "value": value}
    return checks


def classify_drift(
    predicted_changes: int,
    actual_changes: int,
    unresolved_changes: int,
    validation_status: str,
    has_blocking_failure: bool,
) -> str:
    if has_blocking_failure or validation_status in ("BLOCKED", "FAIL"):
        return "blocking_drift"
    if unresolved_changes > 0:
        return "unresolved_drift"
    if actual_changes > 0 and validation_status == "PASS":
        return "remediated_drift"
    if predicted_changes == 0 and actual_changes == 0 and validation_status == "PASS":
        return "no_drift"
    return "unresolved_drift"


def build_validation_document(
    node_id: str,
    environment: str,
    hardware_profile: str,
    git_sha: str,
    simulated: bool,
    checks_data: Dict[str, Dict[str, Any]],
    generated_at: str | None = None,
    hardware_profile_spec: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    if not generated_at:
        generated_at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    spec = {**REQUIRED_CHECKS_SPEC, **_expected_harness_checks(hardware_profile_spec)}
    if _rocm_checks(hardware_profile_spec):
        for name in ("level_zero", "pytorch_xpu", "intel_gpu_stack_status"):
            spec.pop(name)
    checks: List[Dict[str, Any]] = []
    has_blocked = False
    has_fail = False
    has_not_tested = False
    blocking_failures = 0
    failed_checks = 0
    warnings = 0
    not_tested = 0
    not_applicable = 0

    for check_id, check_spec in spec.items():
        user_check = checks_data.get(check_id, {})
        if not isinstance(user_check, dict):
            user_check = {"status": "FAIL", "observed": wrap_summary_value("Invalid check record")}
        status = user_check.get("status", "NOT_TESTED")
        severity = user_check.get("severity", check_spec["severity"])
        if status not in ("PASS", "FAIL", "BLOCKED", "NOT_TESTED", "NOT_APPLICABLE"):
            user_check = {**user_check, "observed": wrap_summary_value(f"Invalid check status: {status!r}")}
            severity = check_spec["severity"]
            status = "FAIL"
        
        expected_raw = user_check.get("expected", {"summary": check_spec["summary"], "value": check_spec["value"]})
        if status == "NOT_TESTED":
            observed_raw = user_check.get("observed", {"summary": "not observed", "value": None})
        elif status == "NOT_APPLICABLE":
            observed_raw = user_check.get("observed", {"summary": "not applicable for architecture/profile", "value": "NOT_APPLICABLE"})
        else:
            observed_raw = user_check.get("observed", expected_raw)
        evidence_refs = user_check.get("evidence_refs", [f"{check_id}_evidence.json"])

        if severity == "warning":
            warnings += 1

        if status == "BLOCKED":
            has_blocked = True
            blocking_failures += 1
        elif status == "FAIL":
            if severity == "blocking":
                status = "BLOCKED"
                has_blocked = True
                blocking_failures += 1
            else:
                has_fail = True
                failed_checks += 1
        elif status == "NOT_TESTED":
            has_not_tested = True
            not_tested += 1
        elif status == "NOT_APPLICABLE":
            not_applicable += 1

        checks.append({
            "id": check_id,
            "category": check_spec["category"],
            "classification": check_spec["classification"],
            "severity": severity,
            "status": status,
            "expected": wrap_summary_value(expected_raw),
            "observed": wrap_summary_value(observed_raw),
            "evidence_refs": evidence_refs,
        })

    if has_blocked:
        overall_status = "BLOCKED"
        classification = "blocked"
    elif has_fail:
        overall_status = "FAIL"
        classification = "degraded"
    elif has_not_tested:
        overall_status = "NOT_TESTED"
        classification = "incomplete"
    else:
        overall_status = "PASS"
        classification = "healthy"

    return {
        "schema_version": "1.0.0",
        "generated_at": generated_at,
        "git_sha": git_sha,
        "simulated": simulated,
        "status": overall_status,
        "node": {
            "id": node_id,
            "environment": environment,
            "hardware_profile": hardware_profile,
        },
        "checks": checks,
        "summary": {
            "blocking_failures": blocking_failures,
            "failed_checks": failed_checks,
            "warnings": warnings,
            "not_tested": not_tested,
            "not_applicable": not_applicable,
            "classification": classification,
        },
    }


def _evidence_check(rule_status: Any, expected: Any, observed: Any, ref: str) -> Dict[str, Any]:
    status = {"pass": "PASS", "fail": "FAIL", "not_applicable": "NOT_APPLICABLE"}.get(
        str(rule_status).lower(), "NOT_TESTED"
    )
    return {"status": status, "expected": wrap_summary_value(expected), "observed": wrap_summary_value(observed),
            "evidence_refs": [ref]}


def _unreadable(ref: str, error: Exception) -> Dict[str, Any]:
    return {"status": "NOT_TESTED", "expected": wrap_summary_value("readable evidence"),
            "observed": wrap_summary_value(f"evidence unreadable: {type(error).__name__}"), "evidence_refs": [ref]}


# Evidence rule -> validation check id. A check is filled only from a rule the evidence actually records.
_HARDWARE_RULES = {"cpu_model": "cpu", "machine_model": "machine_model", "gpu_count": "gpu_count",
                   "gpu_model_match": "gpu_model", "gpu_memory": "gpu_vram", "level_zero_detected": "level_zero"}
_PCI_RULES = {"pcie_link_health": "pcie_topology", "resizable_bar_enabled": "rebar"}


def discover_evidence_checks(
    evidence_dir: str | Path | None,
    profile_spec: Dict[str, Any] | None,
    checks_data: Dict[str, Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    """Fill checks that have no explicit input from evidence files the collectors wrote.

    Every status and observed value comes from the evidence document itself; a check without evidence stays absent
    (and is reported NOT_TESTED), and unreadable evidence is reported NOT_TESTED with the reason. Nothing is defaulted
    to PASS: a verdict must point at an observation."""
    if not evidence_dir or not Path(evidence_dir).exists():
        return checks_data
    ev_path = Path(evidence_dir)

    search_dirs = [ev_path, ev_path / "manual"]

    hardware_rules = _HARDWARE_RULES.copy()
    rocm = _rocm_checks(profile_spec)
    if rocm:
        del hardware_rules["level_zero_detected"]
        hardware_rules.update({name: name for name in rocm})

    for name, rules in (("hardware.json", hardware_rules), ("pci.json", _PCI_RULES)):
        found = next((d / name for d in search_dirs if (d / name).exists()), None)
        if found is None:
            continue
        try:
            records = json.loads(found.read_text(encoding="utf-8")).get("checks", [])
            if not isinstance(records, list) or any(
                not isinstance(row, dict) or not isinstance(row.get("rule"), str) for row in records
            ):
                raise ValueError("invalid hardware check list")
        except (OSError, ValueError, AttributeError) as error:
            for check_id in rules.values():
                checks_data.setdefault(check_id, _unreadable(found.name, error))
            continue
        collected = {}
        for record in records:
            check_id = rules.get(record["rule"])
            if not check_id or check_id in checks_data:
                continue
            if check_id in collected:
                collected[check_id] = _evidence_check("FAIL", "one observation", "duplicate rule", found.name)
            else:
                collected[check_id] = _evidence_check(
                    record.get("status"), record.get("expected"), record.get("observed"), found.name
                )
        checks_data.update(collected)

    if rocm:
        return checks_data
    xpu_file = ev_path / "xpu-validation.json"
    if xpu_file.exists() and "pytorch_xpu" not in checks_data:
        try:
            doc = json.loads(xpu_file.read_text(encoding="utf-8"))
            expected = (profile_spec or {}).get("gpu", {}).get("count_expected", 2)
            observed = doc.get("observed_count", doc.get("device_count"))
            status = doc.get("status")
            if str(status).lower() == "pass" and (
                type(observed) is not int or observed != expected
                or any(
                    type(doc[key]) is not int or doc[key] != expected
                    for key in ("expected_count", "expected_device_count", "device_count")
                    if key in doc
                )
                or doc.get("physical_acceptance", True) is not True
                or "target_device_index" in doc
            ):
                status = "FAIL"
            checks_data["pytorch_xpu"] = _evidence_check(status, expected, observed, xpu_file.name)
        except (OSError, ValueError, AttributeError) as error:
            checks_data["pytorch_xpu"] = _unreadable(xpu_file.name, error)

    return checks_data


def _systemctl(*args: str) -> str:
    try:
        return subprocess.run(["systemctl", *args], capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _vault_login(config_path: Path) -> Dict[str, Any]:
    """AppRole login with the node's own Vault client config; the token is revoked at once and nothing is printed."""
    expected = wrap_summary_value("AppRole login succeeds")
    refs = [str(config_path)]
    if not config_path.exists():
        return {"status": "NOT_TESTED", "expected": expected, "observed": wrap_summary_value("no Vault client config"),
                "evidence_refs": refs}
    try:
        cfg = json.loads(config_path.read_text(encoding="utf-8"))
        body = json.dumps({"role_id": Path(cfg["role_id_file"]).read_text(encoding="utf-8").strip(),
                           "secret_id": Path(cfg["secret_id_file"]).read_text(encoding="utf-8").strip()}).encode()
        context = ssl.create_default_context(cafile=cfg["ca_cert"])
        addr = cfg["vault_addr"].rstrip("/")
    except (OSError, ValueError, KeyError) as error:
        return {"status": "NOT_TESTED", "expected": expected,
                "observed": wrap_summary_value(f"Vault client config unusable: {type(error).__name__}"), "evidence_refs": refs}
    try:
        request = urllib.request.Request(addr + "/v1/auth/approle/login", body, {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, context=context, timeout=10) as response:
            auth = json.load(response)["auth"]
        revoke = urllib.request.Request(addr + "/v1/auth/token/revoke-self", b"", {"X-Vault-Token": auth["client_token"]})
        urllib.request.urlopen(revoke, context=context, timeout=10).close()
    except urllib.error.HTTPError as error:
        return {"status": "FAIL", "expected": expected, "observed": wrap_summary_value(f"login refused: HTTP {error.code}"),
                "evidence_refs": refs}
    except (OSError, ValueError, KeyError) as error:
        return {"status": "FAIL", "expected": expected,
                "observed": wrap_summary_value(f"Vault unreachable or invalid reply: {type(error).__name__}"), "evidence_refs": refs}
    return {"status": "PASS", "expected": expected,
            "observed": wrap_summary_value(f"login ok at {addr}, policies {sorted(auth.get('policies') or [])}"),
            "evidence_refs": refs}


def _reconcile_check(stamp: Path, max_age_hours: float, now: datetime.datetime) -> Dict[str, Any]:
    """Reconciliation runs from the controller (the gateway CA key never leaves it) and stamps the host on success."""
    expected = wrap_summary_value(f"successful reconciliation within {max_age_hours:g} h")
    refs = [str(stamp)]
    try:
        doc = json.loads(stamp.read_text(encoding="utf-8"))
        completed = datetime.datetime.strptime(doc["completed_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    except FileNotFoundError:
        return {"status": "FAIL", "expected": expected, "observed": wrap_summary_value("no reconciliation stamp"),
                "evidence_refs": refs}
    except (OSError, ValueError, KeyError, TypeError) as error:
        return {"status": "FAIL", "expected": expected,
                "observed": wrap_summary_value(f"reconciliation stamp unreadable: {type(error).__name__}"), "evidence_refs": refs}
    age_hours = (now - completed).total_seconds() / 3600
    fresh = doc.get("result") == "success" and 0 <= age_hours <= max_age_hours
    return {"status": "PASS" if fresh else "FAIL", "expected": expected,
            "observed": wrap_summary_value(f"{doc.get('result')} at {doc['completed_at']} ({age_hours:.1f} h ago), "
                                           f"snapshot {str(doc.get('git_sha', 'unknown'))[:12]}"),
            "evidence_refs": refs}


def _tail_lines(path: Path, max_bytes: int = 4 * 1024 * 1024) -> list[str]:
    with path.open("rb") as handle:
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        handle.seek(max(0, size - max_bytes))
        data = handle.read().decode("utf-8", errors="replace").splitlines()
    return data[1:] if size > max_bytes else data  # the first line may be partial


def _unique_evidence_fields(pairs: list[tuple[str, Any]]) -> Dict[str, Any]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate evidence field")
    return fields


def _inference_check(evidence: Path, workers: list[str], window_hours: float, now: datetime.datetime) -> Dict[str, Any]:
    """Each production worker served a validated completion recently, observed in the gateway's evidence chain (the host
    may not originate inference itself). No traffic is NOT_TESTED, not a failure."""
    expected = wrap_summary_value(f"validated completion on each of {len(workers)} workers within {window_hours:g} h")
    refs = [str(evidence)]
    try:
        lines = _tail_lines(evidence)
    except OSError as error:
        return {"status": "NOT_TESTED", "expected": expected,
                "observed": wrap_summary_value(f"gateway evidence unreadable: {type(error).__name__}"), "evidence_refs": refs}
    cutoff = now - datetime.timedelta(hours=window_hours)
    last: Dict[str, str] = {}
    for line in lines:
        try:
            record = json.loads(line, object_pairs_hook=_unique_evidence_fields)
        except (ValueError, RecursionError):
            continue
        if not isinstance(record, dict):
            continue
        if record.get("event") != "response_validated" or record.get("termination") not in ("stop", "tool_calls"):
            continue
        worker, at = record.get("worker_id"), str(record.get("recorded_at", ""))
        # fromisoformat normalizes invalid offset minutes and truncates sub-microseconds.
        timestamp = re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
            r"(?:[.]([0-9]+))?(?:Z|[+-][0-9]{2}:[0-5][0-9])", at
        )
        if not timestamp:
            continue
        try:
            when = datetime.datetime.fromisoformat(at)
        except ValueError:
            continue
        if when.tzinfo is None or worker not in workers or not cutoff <= when <= now:
            continue
        if when == now and (timestamp.group(1) or "")[6:].strip("0"):
            continue
        stamp = when.astimezone(datetime.timezone.utc).isoformat(timespec="microseconds")
        if stamp > last.get(worker, ""):
            last[worker] = stamp
    missing = [w for w in workers if w not in last]
    observed = ", ".join(f"{w} {last[w][:19]}Z" for w in workers if w in last)
    if missing:
        observed = (observed + "; " if observed else "") + "no validated completion: " + ", ".join(missing)
    return {"status": "NOT_TESTED" if missing else "PASS", "expected": expected,
            "observed": wrap_summary_value(observed), "evidence_refs": refs}


def _version_at_least(value: str, minimum: tuple[int, ...]) -> bool | None:
    parts = re.findall(r"\d+", value)
    return tuple(int(p) for p in parts[:len(minimum)]) >= minimum if parts else None


def _gpu_stack_check(checks_data: Dict[str, Dict[str, Any]], os_release: Path) -> Dict[str, Any]:
    """The B65 stack acceptance checklist (docs/intel-gpu.md), item by item, from observations only."""
    try:
        release = dict(line.split("=", 1) for line in os_release.read_text(encoding="utf-8").splitlines() if "=" in line)
    except (OSError, UnicodeError):
        release = {}
    distribution = release.get("ID", "").strip().strip("'\"")
    # VERSION carries the point release ("26.04.1 LTS (...)"); VERSION_ID only "26.04".
    pattern = r"[0-9]{2}\.[0-9]{2}(?:\.[0-9]{1,3})?" if distribution == "ubuntu" else r"\d+(?:\.\d+)*"
    version = (re.match(pattern + r"(?=\s|$)", release.get("VERSION", "").strip("'\""))
               or re.fullmatch(pattern, release.get("VERSION_ID", "").strip("'\"")))
    version_id = version.group(0) if version else ""
    identity = "Ubuntu" if distribution == "ubuntu" else distribution or "unknown"
    kernel = os.uname().release
    def from_check(check_id: str) -> str:
        return checks_data.get(check_id, {}).get("status", "NOT_TESTED")
    release_ok = None
    if distribution and distribution != "ubuntu":
        release_ok = False
    elif distribution == "ubuntu" and version_id:
        release_ok = _version_at_least(version_id, (24, 4, 4))
    items = {
        "ubuntu>=24.04.4": "NOT_TESTED" if release_ok is None else ("PASS" if release_ok else "FAIL"),
        "kernel>=6.17": {None: "NOT_TESTED", True: "PASS", False: "FAIL"}[_version_at_least(kernel, (6, 17))],
        "two_b65_enumerated": from_check("gpu_count"),
        "b65_classified": from_check("gpu_model"),
        "level_zero_and_pytorch_xpu": ("PASS" if from_check("level_zero") == from_check("pytorch_xpu") == "PASS"
                                       else ("FAIL" if "FAIL" in (from_check("level_zero"), from_check("pytorch_xpu"))
                                             else "NOT_TESTED")),
    }
    status = "FAIL" if "FAIL" in items.values() else ("PASS" if set(items.values()) == {"PASS"} else "NOT_TESTED")
    return {"status": status, "expected": wrap_summary_value("acceptance checklist passes in place"),
            "observed": wrap_summary_value(f"{identity} {version_id or '?'}, kernel {kernel}; "
                                           + ", ".join(f"{k} {v}" for k, v in items.items())),
            "evidence_refs": [str(os_release), "uname -r", "gpu_count", "gpu_model", "level_zero", "pytorch_xpu"]}


def observe_live_checks(
    checks_data: Dict[str, Dict[str, Any]],
    *,
    required_units: list[str],
    reconcile_stamp: str | None,
    vault_config: str | None,
    reconcile_max_age_hours: float = 2.0,
    now: datetime.datetime | None = None,
    inference_workers: list[str] | None = None,
    gateway_evidence: str | None = None,
    inference_window_hours: float = 24.0,
    gpu_stack_gate: bool = False,
    os_release: str = "/etc/os-release",
) -> Dict[str, Dict[str, Any]]:
    """Checks the aggregator observes itself on the managed node (it runs there as root). A check whose input is not
    configured stays NOT_TESTED; an observed problem is a FAIL with the observed state, never a PASS."""
    if required_units and "required_services" not in checks_data:
        states = {unit: _systemctl("is-active", unit) or "unknown" for unit in required_units}
        inactive = sorted(f"{unit}={state}" for unit, state in states.items() if state != "active")
        checks_data["required_services"] = {
            "status": "FAIL" if inactive else "PASS",
            "expected": wrap_summary_value(f"{len(states)} units active"),
            "observed": wrap_summary_value("all active" if not inactive else "not active: " + ", ".join(inactive)),
            "evidence_refs": ["systemctl is-active"]}
    if reconcile_stamp and "scheduled_reconciliation" not in checks_data:
        checks_data["scheduled_reconciliation"] = _reconcile_check(Path(reconcile_stamp), reconcile_max_age_hours,
                                                                   now or datetime.datetime.now(datetime.timezone.utc))
    if vault_config and "vault_access" not in checks_data:
        checks_data["vault_access"] = _vault_login(Path(vault_config))
    if inference_workers and gateway_evidence and "single_gpu_inference" not in checks_data:
        checks_data["single_gpu_inference"] = _inference_check(Path(gateway_evidence), inference_workers, inference_window_hours,
                                                               now or datetime.datetime.now(datetime.timezone.utc))
    if gpu_stack_gate and "intel_gpu_stack_status" not in checks_data:
        checks_data["intel_gpu_stack_status"] = _gpu_stack_check(checks_data, Path(os_release))
    return checks_data


def apply_not_applicable(checks_data: Dict[str, Dict[str, Any]], declarations: list[str]) -> Dict[str, Dict[str, Any]]:
    """Operator-declared applicability (``CHECK=REASON``, from inventory): the check does not apply to this host's
    configuration, and the reason is recorded. An observed result for the same check always wins."""
    for declaration in declarations:
        check_id, sep, reason = declaration.partition("=")
        if not sep or not check_id.strip() or not reason.strip():
            raise ValueError(f"--not-applicable needs CHECK=REASON, got {declaration!r}")
        checks_data.setdefault(check_id.strip(), {
            "status": "NOT_APPLICABLE", "expected": wrap_summary_value("not applicable"),
            "observed": wrap_summary_value(reason.strip()), "evidence_refs": ["inventory:validation_not_applicable"]})
    return checks_data


def main() -> int:
    parser = argparse.ArgumentParser(description="Aggregate validation checks")
    parser.add_argument("--node-id", default="ai-p620-01", help="Node ID")
    parser.add_argument("--environment", default="production", help="Environment")
    parser.add_argument("--hardware-profile", default="p620_dual_b65", help="Hardware profile")
    parser.add_argument("--git-sha", default="0000000000000000000000000000000000000000", help="Git commit SHA")
    parser.add_argument("--simulated", action="store_true", help="Mark run as simulated")
    parser.add_argument("--input-json", default=None, help="Path to input checks JSON")
    parser.add_argument("--evidence-dir", default=None, help="Path to evidence directory")
    parser.add_argument("--required-unit", action="append", default=[], help="systemd unit that must be active (repeatable)")
    parser.add_argument("--reconcile-stamp", default=None, help="Stamp the controller-side reconciliation writes on success")
    parser.add_argument("--reconcile-max-age-hours", type=float, default=2.0, help="Oldest acceptable reconciliation stamp")
    parser.add_argument("--vault-config", default=None, help="Vault client config (platform-credentials.json) to test")
    parser.add_argument("--inference-worker", action="append", default=[], help="Worker that must serve validated completions")
    parser.add_argument("--gateway-evidence", default=None, help="Gateway evidence chain (JSONL) to read completions from")
    parser.add_argument("--gpu-stack-gate", action="store_true", help="Evaluate the B65 stack acceptance checklist")
    parser.add_argument("--not-applicable", action="append", default=[], metavar="CHECK=REASON",
                        help="Declare a check not applicable to this host's configuration (repeatable)")
    parser.add_argument("--output", default=None, help="Path to write validation.json")
    parser.add_argument("--text-summary", default=None, help="Path to write summary txt")
    parser.add_argument("--hardware-profile-json", default=None,
                        help="Expected hardware profile JSON (path or inline) for harness value derivation")
    args = parser.parse_args()

    checks_data: Dict[str, Dict[str, Any]] = {}
    if args.input_json and Path(args.input_json).exists():
        checks_data = json.loads(Path(args.input_json).read_text(encoding="utf-8"))

    profile_spec: Dict[str, Any] | None = None
    if args.hardware_profile_json:
        try:
            spec_path = Path(args.hardware_profile_json)
            if spec_path.exists():
                profile_spec = json.loads(spec_path.read_text(encoding="utf-8"))
            else:
                profile_spec = json.loads(args.hardware_profile_json)
        except OSError:
            profile_spec = json.loads(args.hardware_profile_json)

    if args.evidence_dir:
        checks_data = discover_evidence_checks(args.evidence_dir, profile_spec, checks_data)
    checks_data = apply_not_applicable(checks_data, args.not_applicable)
    checks_data = observe_live_checks(checks_data, required_units=args.required_unit,
                                      reconcile_stamp=args.reconcile_stamp, vault_config=args.vault_config,
                                      reconcile_max_age_hours=args.reconcile_max_age_hours,
                                      inference_workers=args.inference_worker, gateway_evidence=args.gateway_evidence,
                                      gpu_stack_gate=args.gpu_stack_gate and not _rocm_checks(profile_spec))

    doc = build_validation_document(
        node_id=args.node_id,
        environment=args.environment,
        hardware_profile=args.hardware_profile,
        git_sha=args.git_sha,
        simulated=args.simulated,
        checks_data=checks_data,
        hardware_profile_spec=profile_spec,
    )

    formatted_json = json.dumps(doc, indent=2)
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(formatted_json, encoding="utf-8")

    if args.text_summary:
        sum_path = Path(args.text_summary)
        sum_path.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            f"Validation Status: {doc['status']} ({doc['summary']['classification']})",
            f"Node: {doc['node']['id']} ({doc['node']['environment']})",
            f"Hardware Profile: {doc['node']['hardware_profile']}",
            f"Simulated: {doc['simulated']}",
            f"Blocking Failures: {doc['summary']['blocking_failures']}",
            f"Failed Checks: {doc['summary']['failed_checks']}",
            f"Not Tested: {doc['summary']['not_tested']}",
            f"Not Applicable: {doc['summary'].get('not_applicable', 0)}",
            "",
            "Checks:",
        ]
        for c in doc["checks"]:
            lines.append(f"  - [{c['status']}] {c['id']} (expected: {c['expected']['summary']}, observed: {c['observed']['summary']})")
        sum_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(formatted_json)
    return 0 if doc["status"] in ("PASS", "NOT_TESTED") else 1


if __name__ == "__main__":
    sys.exit(main())
