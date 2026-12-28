"""Loopback-only synthetic HTTPS tests with disposable, unrelated test PKI."""
from datetime import datetime, timedelta, timezone
import hashlib
import http.client
from http.server import ThreadingHTTPServer
import ipaddress
import json
from pathlib import Path
import ssl
import socket
import sys
import threading
import time

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/ec1"))
from canonical import request_digest
from provider import Principal, Provider
from transport import handler_for
import transport
from scripts.invariant_evidence import require


def test_https_identity_invariant(tmp_path, monkeypatch):
    now = datetime.now(timezone.utc)
    def key():
        return ec.generate_private_key(ec.SECP256R1())
    ca_key = key()
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "disposable EC-1 CA")])
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name)
          .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
          .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=1))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .sign(ca_key, hashes.SHA256()))
    ca_path = tmp_path / "ca.pem"
    ca_path.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    def issue(name, usage):
        private = key()
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(ca_name)
                   .public_key(private.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=1))
                   .add_extension(x509.ExtendedKeyUsage([usage]), critical=False))
        if usage == ExtendedKeyUsageOID.SERVER_AUTH:
            builder = builder.add_extension(x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
        cert = builder.sign(ca_key, hashes.SHA256())
        cp, kp = tmp_path / (name + ".pem"), tmp_path / (name + ".key")
        cp.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        kp.write_bytes(private.private_bytes(serialization.Encoding.PEM,
                       serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        kp.chmod(0o600)
        return cp, kp, hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()
    server_cert, server_key, _ = issue("server", ExtendedKeyUsageOID.SERVER_AUTH)
    client_cert, client_key, fingerprint = issue("client", ExtendedKeyUsageOID.CLIENT_AUTH)
    other_cert, other_key, _ = issue("other", ExtendedKeyUsageOID.CLIENT_AUTH)
    provider = Provider(tmp_path / "state.sqlite", lambda: 1000)
    principal = Principal("tenant", "domain", "conformance-client", "worker-base-001", "session-A", "workload")
    request = json.loads((ROOT / "schemas/ec1/fixtures/same_key_duplicate.json").read_text())["operation_sequence"][0]["request"]
    request["admission_fence"] = provider.grant(principal, "test-grant", request)
    request["request_digest"] = request_digest(request)
    candidate = request["candidate_manifest"]
    handler = handler_for(provider, {fingerprint: principal}, {
        "capability_expires": 2000, "expected_manifest": candidate["manifest_digest"],
        "expected_policy": candidate["policy_digest"]})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(server_cert, server_key)
    context.load_verify_locations(cafile=ca_path)
    context.verify_mode = ssl.CERT_REQUIRED
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    def send(cert=None, private=None, data=None):
        client = ssl.create_default_context(cafile=ca_path)
        if cert:
            client.load_cert_chain(cert, private)
        conn = http.client.HTTPSConnection("127.0.0.1", server.server_port, context=client, timeout=5)
        try:
            conn.request("POST", "/ec1/submit_job", body=data or json.dumps(request),
                         headers={"Content-Type": "application/json"})
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()
    try:
        with pytest.raises((ssl.SSLError, ConnectionError, http.client.RemoteDisconnected)):
            send()
        assert send(client_cert, client_key)[0] == 200
        require(send(other_cert, other_key)[0] == 403, "EC_TLS_IDENTITY")
        duplicate = json.dumps(request)[:-1] + ', "worker_id": ' + json.dumps(request["worker_id"]) + '}'
        require(send(client_cert, client_key, duplicate)[0] == 400, "EC_TLS_DUPLICATE")
        monkeypatch.setattr(transport, "REQUEST_TIMEOUT", 0.2)
        client = ssl.create_default_context(cafile=ca_path)
        client.load_cert_chain(client_cert, client_key)
        with socket.create_connection(("127.0.0.1", server.server_port), timeout=3) as raw:
            with client.wrap_socket(raw, server_hostname="127.0.0.1") as tls:
                tls.sendall(b"POST /ec1/submit_job HTTP/1.0\r\nContent-Type: application/json\r\nContent-Length: 100\r\n\r\n{")
                try:
                    response = tls.recv(1024)
                except TimeoutError:
                    response = b""
                require(b" 408 " in response, "EC_TLS_TIMEOUT")
        with socket.create_connection(("127.0.0.1", server.server_port), timeout=3) as raw:
            with client.wrap_socket(raw, server_hostname="127.0.0.1") as tls:
                started = time.monotonic()
                closed = False
                for chunk in [b"POST /ec1/submit_job HTTP/1.0\r\n", *([b"X"] * 12)]:
                    try:
                        tls.sendall(chunk)
                    except OSError:
                        closed = True
                        break
                    time.sleep(0.06)
                require(closed and time.monotonic() - started < 0.65, "EC_TLS_HEADER_DEADLINE")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
