"""Render scoped rc.99 lookups without the global index discovery request."""

import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import threading
import subprocess
import sys


def catalog_query() -> dict:
    """Read all run records without relevance ranking on rc.99."""
    return {
        "size": 1500,
        "sort": ["_doc"],
        "query": {"bool": {"filter": [{"term": {"doc_kind": "run"}}]}},
    }


def validate_catalog(response: dict) -> None:
    shards = response["_shards"]
    hits = response["hits"]
    rows = hits["hits"]
    if (
        response["timed_out"] is not False
        or shards["failed"] != 0
        or shards["total"] <= 0
        or shards["successful"] != shards["total"]
        or hits["total"] != {"relation": "eq", "value": len(rows)}
        or len({row["_id"] for row in rows}) != len(rows)
    ):
        raise ValueError("incomplete catalog")
    for row in rows:
        source = row["_source"]
        if source.get("doc_kind") != "run" or not all(
            isinstance(source.get(field), str) and source[field].strip()
            for field in ("prefix", "root")
        ):
            raise ValueError("invalid ownership record")


class CatalogGate:
    """Serialize startup through one complete native ownership check."""

    def __init__(self) -> None:
        self.ready = False
        self.pending = False

    def prepare(self, method: str, path: str, body: bytes) -> bytes:
        self.pending = False
        if method == "POST" and path == "/autoindex-catalog/_search":
            query = catalog_query()
            if json.loads(body) == {"size": 500, "query": query["query"]}:
                self.ready = False
                self.pending = True
                return json.dumps(query).encode()
        if not self.ready and method not in ("GET", "HEAD"):
            raise PermissionError("catalog not verified")
        return body

    def accept(self, status: int, data: bytes) -> None:
        if self.pending:
            self.pending = False
            if status != 200 or json.loads(data).get("timed_out") is not False:
                raise ValueError("catalog unavailable")
            validate_catalog(json.loads(data))
            self.ready = True


def autoindex(args: list[str]) -> int:
    gate = CatalogGate()

    class Adapter(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            pass

        def forward(self) -> None:
            conn = http.client.HTTPConnection("127.0.0.1", 9200, timeout=40)
            try:
                if self.headers.get("Transfer-Encoding") or not self.path.startswith("/"):
                    raise ValueError("unsupported framing")
                length = int(self.headers.get("Content-Length", "0"))
                if length < 0:
                    raise ValueError("invalid length")
                body = gate.prepare(self.command, self.path, self.rfile.read(length))
                headers = {k: v for k, v in self.headers.items() if k.lower() in
                           ("content-type", "content-encoding", "accept", "authorization")}
                conn.request(self.command, self.path, body, headers)
                response = conn.getresponse()
                data = response.read()
                gate.accept(response.status, data)
            except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, AttributeError):
                self.send_error(502, "XERJ request or catalog validation failed")
                return
            finally:
                conn.close()
            self.send_response(response.status)
            self.send_header("Content-Type", response.getheader("Content-Type", "application/json"))
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = forward

    with HTTPServer(("127.0.0.1", 0), Adapter) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            return subprocess.run([*args, "--url", url]).returncode
        finally:
            server.shutdown()
            thread.join()


def main(args: list[str]) -> int:
    if args[1] == "autoindex":
        return autoindex(args)
    try:
        query = subprocess.run([*args, "--json"], stdout=subprocess.PIPE, timeout=12)
        if query.returncode:
            return query.returncode
        response = json.loads(query.stdout)
        shards = response["_shards"]
        if (response["timed_out"] is not False or shards["failed"] != 0
                or any(type(shards[key]) is not int or shards[key] < 0 for key in ("successful", "total"))
                or shards["successful"] != shards["total"]):
            raise ValueError("incomplete search")
        hits = response["hits"]["hits"]
        if not isinstance(hits, list):
            raise ValueError("invalid hits")
        lines = []
        for hit in hits:
            source = hit["_source"]
            path = source.get("ax_path") or source["path"]
            passage = hit.get("fields", {}).get("_passage", [{}])[0]
            line = hit.get("match_line") or source.get("line") or source.get("start_line", "?")
            if not isinstance(path, str) or not path.strip():
                raise ValueError("missing hit path")
            text = passage.get("text") or source.get("code") or source.get("title") or source.get("name")
            if (text is None and hit.get("_index") and hit.get("_id")
                    and set(source) <= {"ax_path", "path", "ax_locator", "start_line"}):
                text = "[no passage returned]"
            if not isinstance(text, str) or not text.strip():
                raise ValueError("missing hit text")
            lines.append(f"{path}:{line}\n{text}")
        print("\n\n".join(lines) or "No hits in scoped search.")
        return 0
    except subprocess.TimeoutExpired as exc:
        print(f"XERJ scoped query exceeded {exc.timeout} seconds", file=sys.stderr)
        return 124
    except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        print(f"Invalid XERJ response ({exc})", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
