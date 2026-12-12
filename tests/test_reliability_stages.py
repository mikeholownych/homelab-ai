from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def load(path):
    return yaml.safe_load((ROOT / path).read_text())


def test_site_fences_before_baseline_and_validates_before_promotion():
    site = load("playbooks/site.yml")
    first = site[0]["pre_tasks"][0]
    assert first["ansible.builtin.import_tasks"] == "../tasks/reliability_fence.yml"
    assert {"always", "fence"} <= set(first["tags"])
    assert site[1]["import_playbook"] == "baseline.yml"
    assert site[-2]["import_playbook"] == "inference.yml"
    assert "converge" in site[-2]["tags"]
    validate, promote = site[-1]["tasks"]
    assert validate["ansible.builtin.import_tasks"].endswith("reliability_validate.yml")
    assert "validate" in validate["tags"]
    assert promote["ansible.builtin.import_tasks"].endswith("reliability_promote.yml")
    assert set(promote["tags"]) == {"never", "promote"}
    assert "when" not in promote
    assert (
        "reliability_converged" in site[-1]["pre_tasks"][0]["ansible.builtin.set_fact"]
    )


def test_serving_dispatch_is_shared_by_site_and_reconcile():
    play = load("playbooks/inference.yml")[0]
    assert play["pre_tasks"][0]["ansible.builtin.import_tasks"].endswith(
        "reliability_fence.yml"
    )
    assert {"inference_worker", "gateway", "reconciler", "monitoring"} <= {
        r["role"] for r in play["roles"]
    }
    site = (ROOT / "playbooks/site.yml").read_text()
    assert "name: host_prep" in site and "name: vault_secrets" in site
    assert "name: llama_cpp_container" not in site
    for task in play["post_tasks"]:
        if "headers" in task.get("ansible.builtin.uri", {}):
            assert task["no_log"] is True
