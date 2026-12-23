"""Authentication strategies, including SMART Backend Services.

A bulk export routinely outlives its access token. Every strategy here is asked
for headers immediately before each request, so a token that expires halfway
through a four-hour download is refreshed rather than fatal.
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Protocol

import httpx

from .errors import AuthError

JWT_BEARER = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
SMART_CONFIG_PATH = "/.well-known/smart-configuration"


class Auth(Protocol):
    """Supplies request headers, refreshing credentials when needed."""

    def headers(self, client: httpx.Client) -> dict[str, str]: ...


class NoAuth:
    """Open server, or a server behind mTLS only."""

    def headers(self, client: httpx.Client) -> dict[str, str]:
        return {}


class StaticTokenAuth:
    """A token obtained elsewhere. Will not be refreshed."""

    def __init__(self, token: str) -> None:
        self._token = token

    def headers(self, client: httpx.Client) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}


def discover_token_endpoint(base_url: str, client: httpx.Client) -> str:
    """Read token_endpoint from the server's SMART configuration."""
    url = base_url.rstrip("/") + SMART_CONFIG_PATH
    response = client.get(url, headers={"Accept": "application/json"})
    if response.status_code >= 400:
        raise AuthError(f"SMART configuration unavailable at {url} ({response.status_code})")
    try:
        config: dict[str, Any] = response.json()
    except ValueError:
        raise AuthError(f"SMART configuration at {url} is not JSON") from None
    endpoint = config.get("token_endpoint")
    if not endpoint:
        raise AuthError(f"SMART configuration at {url} has no token_endpoint")
    return str(endpoint)


class BackendServicesAuth:
    """SMART Backend Services: client_credentials with a signed JWT assertion.

    The client proves itself with a short-lived JWT signed by its private key
    rather than a shared secret. Requires the ``jwt`` extra.
    """

    def __init__(
        self,
        *,
        token_url: str,
        client_id: str,
        private_key: str | bytes,
        scope: str = "system/*.read",
        algorithm: str = "RS384",
        kid: str | None = None,
        assertion_lifetime: int = 300,
        leeway: int = 60,
    ) -> None:
        self.token_url = token_url
        self.client_id = client_id
        self.private_key = private_key
        self.scope = scope
        self.algorithm = algorithm
        self.kid = kid
        self.assertion_lifetime = assertion_lifetime
        self.leeway = leeway
        self._token: str | None = None
        self._expires_at: float = 0.0

    def _assertion(self) -> str:
        try:
            import jwt
        except ModuleNotFoundError:  # pragma: no cover - import guard
            raise AuthError(
                "BackendServicesAuth needs PyJWT: pip install 'bulkfhir[jwt]'"
            ) from None

        now = int(time.time())
        claims = {
            "iss": self.client_id,
            "sub": self.client_id,
            "aud": self.token_url,
            "exp": now + self.assertion_lifetime,
            "jti": str(uuid.uuid4()),
        }
        headers = {"kid": self.kid} if self.kid else None
        return jwt.encode(claims, self.private_key, algorithm=self.algorithm, headers=headers)

    def fetch_token(self, client: httpx.Client) -> str:
        form = {
            "grant_type": "client_credentials",
            "client_assertion_type": JWT_BEARER,
            "client_assertion": self._assertion(),
            "scope": self.scope,
        }
        response = client.post(
            self.token_url,
            data=form,
            headers={"Accept": "application/json"},
        )
        if response.status_code >= 400:
            raise AuthError(
                f"token endpoint returned {response.status_code}: {response.text[:400]}"
            )
        payload: dict[str, Any] = response.json()
        token = payload.get("access_token")
        if not token:
            raise AuthError("token response contained no access_token")
        expires_in = float(payload.get("expires_in") or 300)
        self._token = str(token)
        self._expires_at = time.time() + expires_in
        return self._token

    def headers(self, client: httpx.Client) -> dict[str, str]:
        if self._token is None or time.time() >= self._expires_at - self.leeway:
            self.fetch_token(client)
        return {"Authorization": f"Bearer {self._token}"}
