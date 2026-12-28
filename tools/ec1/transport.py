"""Offline HTTPS adapter for synthetic submissions. No listener or execution entry point."""
import hashlib
from http.server import BaseHTTPRequestHandler
import json
import socket
import threading
import time

from canonical import canonical
from provider import Denied
from qualify import unique_object, reject_constant

MAX_BODY = 2 * 1024 * 1024
REQUEST_TIMEOUT = 5


def decode_request(data):
    if len(data) > MAX_BODY:
        raise Denied("request_too_large", 413)
    try:
        obj = json.loads(data.decode("utf-8"), object_pairs_hook=unique_object, parse_constant=reject_constant)
        canonical(obj)
        return obj
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise Denied("invalid_request", 400) from exc


def handler_for(provider, identities, admission_context):
    """Bind peer certificate SHA-256 to controller-owned identity and admission policy."""
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(REQUEST_TIMEOUT)
            super().setup()

        def handle_one_request(self):
            def expire():
                try:
                    self.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            self.header_deadline = threading.Timer(REQUEST_TIMEOUT, expire)
            self.header_deadline.daemon = True
            self.header_deadline.start()
            try:
                super().handle_one_request()
            except OSError:
                self.close_connection = True
            finally:
                self.header_deadline.cancel()

        def parse_request(self):
            try:
                return super().parse_request()
            finally:
                self.header_deadline.cancel()

        def log_message(self, *_args):
            pass

        def do_POST(self):
            try:
                cert = self.connection.getpeercert(binary_form=True)
                principal = identities.get(hashlib.sha256(cert).hexdigest()) if cert else None
                if principal is None:
                    raise Denied("unauthorized_request", 403)
                if self.path != "/ec1/submit_job":
                    raise Denied("unsupported_operation", 404)
                if self.headers.get("Transfer-Encoding") or self.headers.get_content_type() != "application/json":
                    raise Denied("invalid_request", 400)
                lengths = self.headers.get_all("Content-Length", [])
                if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit():
                    raise Denied("invalid_request", 400)
                length = int(lengths[0])
                if length > MAX_BODY:
                    raise Denied("request_too_large", 413)
                deadline = time.monotonic() + REQUEST_TIMEOUT
                chunks = []
                remaining = length
                while remaining:
                    budget = deadline - time.monotonic()
                    if budget <= 0:
                        raise TimeoutError()
                    self.connection.settimeout(budget)
                    chunk = self.rfile.read1(min(remaining, 65536))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    remaining -= len(chunk)
                data = b"".join(chunks)
                if len(data) != length:
                    raise Denied("invalid_request", 400)
                request = decode_request(data)
                row, cached = provider.submit(principal, request, **admission_context)
                status, response = 200, {"job_id": row["id"], "state": row["state"], "cached": cached}
            except Denied as exc:
                status, response = exc.status, {"failure_class": exc.reason}
            except TimeoutError:
                status, response = 408, {"failure_class": "request_timeout"}
            except (TypeError, KeyError, ValueError):
                status, response = 400, {"failure_class": "invalid_request"}
            body = json.dumps(response, separators=(",", ":")).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    return Handler
