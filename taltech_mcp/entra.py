import asyncio
import json
import os
from dataclasses import dataclass
from time import monotonic
from uuid import UUID

import httpx
import jwt

KEYS_LIMIT = 128 * 1024


@dataclass(frozen=True)
class EntraSettings:
    tenant_id: UUID
    audience: UUID
    client_id: UUID
    user_id: UUID
    scope: str = "Study.Read"

    @property
    def issuer(self) -> str:
        return f"https://login.microsoftonline.com/{self.tenant_id}/v2.0"

    @classmethod
    def from_env(cls):
        names = ("TENANT_ID", "API_CLIENT_ID", "ALLOWED_CLIENT_ID", "ALLOWED_USER_OID")
        values = [os.getenv(f"TALTECH_ENTRA_{n}") for n in names]
        scope = os.getenv("TALTECH_ENTRA_SCOPE")
        if not any(values) and not scope:
            return None
        try:
            if not all(values) or (
                scope
                and (
                    not scope.isascii()
                    or not scope.isidentifier()
                    and not all(s.isidentifier() for s in scope.split("."))
                )
            ):
                raise ValueError
            return cls(*(UUID(v) for v in values), scope=scope or "Study.Read")
        except (ValueError, TypeError):
            raise ValueError(
                "Configure all four TALTECH_ENTRA_* IDs as GUIDs and a valid scope"
            ) from None


class EntraVerifier:
    def __init__(self, config: EntraSettings) -> None:
        self.config = config
        self._keys: dict = {}
        self._fresh_until = 0.0
        self._next_refresh = 0.0
        self._lock = asyncio.Lock()

    async def _fetch(self) -> dict:
        uri = f"https://login.microsoftonline.com/{self.config.tenant_id}/discovery/v2.0/keys"
        async with httpx.AsyncClient(follow_redirects=False, trust_env=False, timeout=5) as client:
            async with client.stream("GET", uri) as response:
                response.raise_for_status()
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > KEYS_LIMIT:
                        raise ValueError
        data = json.loads(body)
        keys = {}
        for item in data["keys"]:
            if item.get("kty") != "RSA" or item.get("use", "sig") != "sig":
                continue
            # Entra may return the {tenantid} marker for tenant-agnostic keys.
            issuer = item.get("issuer", self.config.issuer)
            if issuer.replace("{tenantid}", str(self.config.tenant_id)) != self.config.issuer:
                continue
            key = jwt.PyJWK.from_dict(item, algorithm="RS256")
            if key.key.key_size >= 2048 and isinstance(key.key_id, str):
                keys[key.key_id] = key.key
        if not keys:
            raise ValueError
        return keys

    async def _key(self, kid: str):
        async with self._lock:
            now = monotonic()
            if now < self._fresh_until and kid in self._keys:
                return self._keys[kid]
            if now < self._next_refresh:
                return None
            self._next_refresh = now + 30
            self._keys = await self._fetch()
            self._fresh_until = monotonic() + 300
            return self._keys.get(kid)

    async def accepts(self, token: str) -> bool:
        if len(token) > 20_000:
            return False
        try:
            header = jwt.get_unverified_header(token)
            kid = header.get("kid")
            if (
                header.get("alg") != "RS256"
                or not isinstance(kid, str)
                or not kid
                or len(kid) > 200
            ):
                return False
            key = await self._key(kid)
            if key is None:
                return False
            c = self.config
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=str(c.audience),
                issuer=c.issuer,
                leeway=30,
                options={
                    "require": ["exp", "nbf", "iat", "tid", "oid", "scp", "azp", "ver"],
                    "strict_aud": True,
                },
            )
            return (
                claims["ver"] == "2.0"
                and claims["tid"] == str(c.tenant_id)
                and claims["oid"] == str(c.user_id)
                and claims["azp"] == str(c.client_id)
                and isinstance(claims["scp"], str)
                and c.scope in claims["scp"].split()
            )
        except (httpx.HTTPError, jwt.PyJWTError, KeyError, TypeError, ValueError, AttributeError):
            return False
