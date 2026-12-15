import json
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize("verb", ["search", "def"])
def test_scoped_client(tmp_path, verb):
    native = tmp_path / "client"
    native.write_text('#!/bin/sh\necho "$@" >> calls\ncat response\nexit "$STATUS"\n')
    native.chmod(0o700)
    script = Path(__file__).resolve().parents[1] / "scripts/xerj-scoped.py"

    def run(data, status=0):
        (tmp_path / "response").write_text(json.dumps(data))
        return subprocess.run(
            ["python3", script, native, verb, "some words", "--prefix", "sample"],
            cwd=tmp_path, env={"STATUS": str(status)}, capture_output=True, text=True,
            timeout=4,
        )

    result = {"timed_out": False, "_shards": {"failed": 0, "total": 1, "successful": 1}, "hits": {"hits": []}}
    miss = run(result)
    assert miss.returncode == 0 and "No hits" in miss.stdout
    assert (tmp_path / "calls").read_text() == f"{verb} some words --prefix sample --json\n"
    assert run(result, 7).returncode == 7
    assert run({}).returncode != 0
    assert run(dict(result, timed_out=True)).returncode != 0
    assert run(dict(result, _shards={"failed": 1})).returncode != 0
    assert run(dict(result, _shards={"failed": 0})).returncode != 0
    result["hits"]["hits"].append({"_source": {"ax_path": "file.py", "line": 4, "code": "hello"}})
    result["hits"]["hits"].append({
        "_source": {"ax_path": "doc.md"}, "match_line": 2,
        "fields": {"_passage": [{"text": "excerpt"}]},
    })
    result["hits"]["hits"].append({
        "_source": {"ax_path": "module.py"},
        "fields": {"_passage": [{"field": "defs", "text": "function hello"}]},
    })
    result["hits"]["hits"].append({"_source": {"ax_path": "src/other.py", "title": "other.py"}})
    hit = run(result)
    assert hit.returncode == 0 and "file.py:4" in hit.stdout and "hello" in hit.stdout
    assert "doc.md:2" in hit.stdout and "excerpt" in hit.stdout
    assert "module.py:?" in hit.stdout
    assert "src/other.py:?\nother.py" in hit.stdout
    result["hits"]["hits"].append({"_source": {"ax_path": "empty.py"}})
    assert run(result).returncode == 1


def test_catalog_lookup_requires_complete_run_set():
    import runpy

    catalog = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/xerj-scoped.py"))
    query = catalog["catalog_query"]()
    assert query["sort"] == ["_doc"] and query["size"] >= 1113
    assert query["query"] == {"bool": {"filter": [{"term": {"doc_kind": "run"}}]}}
    validate = catalog["validate_catalog"]
    row = {"_id": "1", "_source": {"doc_kind": "run", "prefix": "abc", "root": "/sample"}}
    hits = {"total": {"relation": "eq", "value": 1}, "hits": [row]}
    result = {"timed_out": False, "_shards": {"failed": 0, "total": 1, "successful": 1}, "hits": hits}
    validate(result)
    for invalid in [
        dict(result, timed_out=True),
        dict(result, _shards={"failed": 0, "successful": 0, "total": 1}),
        dict(result, hits=dict(hits, total={"relation": "gte", "value": 1})),
        dict(result, hits=dict(hits, hits=[])),
        dict(result, hits=dict(hits, total={"relation": "eq", "value": 2}, hits=[row, row])),
        dict(result, hits=dict(hits, hits=[{"_id": "1", "_source": {}}])),
    ]:
        with pytest.raises(ValueError):
            validate(invalid)


def test_autoindex_requires_validated_catalog():
    import runpy

    client = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/xerj-scoped.py"))
    gate = client["CatalogGate"]()
    request = json.dumps({"size": 500, "query": client["catalog_query"]()["query"]}).encode()
    with pytest.raises(PermissionError):
        gate.prepare("PUT", "/sample-docs", b"")
    body = gate.prepare("POST", "/autoindex-catalog/_search", request)
    assert json.loads(body) == client["catalog_query"]()
    with pytest.raises(ValueError):
        gate.accept(200, b'{"timed_out":true}')
    with pytest.raises(PermissionError):
        gate.prepare("PUT", "/sample-docs", b"")
    gate.prepare("POST", "/autoindex-catalog/_search", request)
    gate.accept(200, json.dumps({
        "timed_out": False, "_shards": {"failed": 0, "total": 1, "successful": 1},
        "hits": {"total": {"relation": "eq", "value": 0}, "hits": []},
    }).encode())
    assert gate.prepare("PUT", "/sample-docs", b"{}") == b"{}"


def test_broad_definition_keeps_ranked_hits(monkeypatch, capsys):
    import runpy

    main = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/xerj-scoped.py"))["main"]
    shards = {"total": 74, "successful": 74, "failed": 0}
    hits = [{"_source": {"ax_path": "clients.py", "line": 312, "code": "def charge_tokens"}},
            {"_source": {"ax_path": "main.yml", "name": "Read tokens"}},
            {"_index": "sample-json", "_id": "1", "_source": {"ax_path": "dashboard.json", "ax_locator": "item"}}]
    hits.append({"_index": "sample-docs", "_id": "2",
                 "_source": {"ax_path": "guide.md", "ax_locator": "h2", "start_line": 8}})
    hits.append({"_index": "sample-docs", "_id": "3", "match_line": 17,
                 "_source": {"ax_path": "other.md", "start_line": 9}})
    response = {"timed_out": False, "_shards": shards, "hits": {"hits": hits}}
    args = ["native", "def", "charge_tokens", "--prefix", "sample"]

    def slow_lookup(command, *, stdout, timeout):
        assert command == [*args, "--json"]
        if timeout < 6:
            raise subprocess.TimeoutExpired(command, timeout)
        assert timeout <= 12
        return subprocess.CompletedProcess(command, 0, json.dumps(response))

    monkeypatch.setattr(subprocess, "run", slow_lookup)
    assert main(args) == 0
    assert capsys.readouterr().out.splitlines() == [
        "clients.py:312", "def charge_tokens", "", "main.yml:?", "Read tokens",
        "", "dashboard.json:?", "[no passage returned]",
        "", "guide.md:8", "[no passage returned]", "", "other.md:17", "[no passage returned]"]
    shards["successful"] = 73
    assert main(args) == 1
    assert not capsys.readouterr().out
