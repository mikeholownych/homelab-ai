"""EPQ-05 and EPQ-08 agree on the gateway's sole public operation."""
import json
from pathlib import Path

import yaml

from scripts.invariant_evidence import require

ROOT = Path(__file__).resolve().parents[1]


def test_public_discovery_policy():
    spec = yaml.safe_load((ROOT / "spec/aihost-system.spec.yml").read_text())
    api = json.loads((ROOT / "schemas/gateway-provider.openapi.json").read_text())
    public = spec["access_control_matrix"]["principals"]["unauthenticated"]
    discovery = "/.well-known/nexus-provider.json"
    assert api["security"] == [{"BearerAuth": []}]
    assert {(path, method) for path, operations in api["paths"].items()
            for method, operation in operations.items()
            if isinstance(operation, dict) and operation.get("security") == []} == {(discovery, "get")}
    require(public == {
        "scopes": [],
        "allowed_endpoints": [discovery],
        "allowed_methods": ["GET", "HEAD"],
        "worker_pinning": "denied",
        "candidate_pinning": "denied",
        "admin_endpoints": "denied",
    }, "EPQ05_DISCOVERY_POLICY")
