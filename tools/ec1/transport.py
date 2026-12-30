"""Offline HTTPS adapter for synthetic submissions. No listener or execution entry point."""
import hashlib
from http.server import BaseHTTPRequestHandler
import json
from datetime import datetime, timezone
import re
import uuid
import socket
import threading
import time

from canonical import canonical
from provider import Denied
from contract import parse_unique

MAX_BODY = 2 * 1024 * 1024
REQUEST_TIMEOUT = 5


def decode_request(data):
    if len(data) > MAX_BODY:
        raise Denied("request_too_large", 413)
    try:
        obj = parse_unique(data.decode("utf-8"))
        canonical(obj)
        return obj
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise Denied("invalid_request", 400) from exc


def response_envelope(request, raw, status, row=None, cached=False, failure=None):
    """Bind responses to the supplied request digest or the raw invalid input."""
    supplied = request.get("request_digest") if isinstance(request, dict) else None
    identity = supplied if isinstance(supplied, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", supplied) else (
        "sha256:" + hashlib.sha256(raw).hexdigest())
    envelope = {"protocol_version": "1.0.0", "message_id": uuid.uuid4().hex,
                "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "request_digest": identity, "http_status": status}
    if failure is not None:
        return {**envelope, "message_type": "error_response", "status": "rejected", "failure_class": failure}
    state = row["state"]
    return {**envelope, "message_type": "submit_job_response", "job_id": row["id"],
            "status": "accepted" if state == "admitted" else state, "cached_result": cached}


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
            request, data = None, b""
            chunks = []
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
                status, response = 200, response_envelope(request, data, 200, row, cached)
            except Denied as exc:
                status, response = exc.status, response_envelope(request, data, exc.status, failure=exc.reason)
            except TimeoutError:
                data = b"".join(chunks)
                status, response = 408, response_envelope(request, data, 408, failure="request_timeout")
            except (TypeError, KeyError, ValueError):
                status, response = 400, response_envelope(request, data, 400, failure="invalid_request")
            body = json.dumps(response, separators=(",", ":")).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    return Handler
