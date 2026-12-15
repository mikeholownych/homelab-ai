"""Run with only the gateway production lock installed, without test dependencies."""
import time

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from orchestrator_runtime.clients import ClientRegistry


def main() -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode("ascii")
    registry = ClientRegistry([], jwt_public_key=public)

    def authorization(expiry: int) -> str:
        claims = {"sub": "lock-probe", "scopes": ["workload"], "exp": expiry}
        return "Bearer " + jwt.encode(claims, key, algorithm="RS256")

    now = int(time.time())
    client = registry.authenticate(authorization(now + 600))
    if client is None or client.client_id != "lock-probe":
        raise RuntimeError("Production gateway rejected a valid RS256 token")
    if registry.authenticate(authorization(now - 600)) is not None:
        raise RuntimeError("Production gateway accepted an expired RS256 token")


if __name__ == "__main__":
    main()
