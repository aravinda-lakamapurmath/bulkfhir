import time

import httpx
import pytest

from bulkfhir.auth import BackendServicesAuth, discover_token_endpoint
from bulkfhir.errors import AuthError

jwt = pytest.importorskip("jwt")
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa


@pytest.fixture(scope="module")
def private_key() -> bytes:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )


def test_discovery_reads_token_endpoint():
    def handler(request):
        assert request.url.path == "/r4/.well-known/smart-configuration"
        return httpx.Response(200, json={"token_endpoint": "https://auth/token"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert discover_token_endpoint("https://fhir/r4", client) == "https://auth/token"


def test_discovery_without_token_endpoint_raises():
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    with pytest.raises(AuthError):
        discover_token_endpoint("https://fhir/r4", client)


def test_assertion_is_signed_and_well_formed(private_key):
    captured = {}

    def handler(request):
        captured.update(dict(httpx.QueryParams(request.content.decode())))
        return httpx.Response(200, json={"access_token": "abc", "expires_in": 300})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    auth = BackendServicesAuth(
        token_url="https://auth/token",
        client_id="my-client",
        private_key=private_key,
        scope="system/Patient.rs",
    )
    assert auth.headers(client) == {"Authorization": "Bearer abc"}

    assert captured["grant_type"] == "client_credentials"
    assert captured["client_assertion_type"] == (
        "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
    )
    assert captured["scope"] == "system/Patient.rs"

    claims = jwt.decode(
        captured["client_assertion"],
        options={"verify_signature": False},
        audience="https://auth/token",
    )
    assert claims["iss"] == claims["sub"] == "my-client"
    assert claims["aud"] == "https://auth/token"
    assert claims["jti"]


def test_token_is_cached_then_refreshed(private_key):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(
            200, json={"access_token": f"t{calls['n']}", "expires_in": 300}
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    auth = BackendServicesAuth(
        token_url="https://auth/token", client_id="c", private_key=private_key
    )
    assert auth.headers(client)["Authorization"] == "Bearer t1"
    assert auth.headers(client)["Authorization"] == "Bearer t1"
    assert calls["n"] == 1

    auth._expires_at = time.time()  # expire it
    assert auth.headers(client)["Authorization"] == "Bearer t2"
    assert calls["n"] == 2


def test_token_endpoint_error_raises(private_key):
    client = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(401, text="nope"))
    )
    auth = BackendServicesAuth(
        token_url="https://auth/token", client_id="c", private_key=private_key
    )
    with pytest.raises(AuthError):
        auth.headers(client)
