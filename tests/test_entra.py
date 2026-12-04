from time import time
from uuid import UUID

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from taltech_mcp.entra import EntraSettings, EntraVerifier
from taltech_mcp.http_app import create_app
from taltech_mcp.service import Settings

IDS = [UUID(int=n) for n in range(1, 5)]


@pytest.fixture
def identity(monkeypatch):
    cfg = EntraSettings(*IDS)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    async def fake_fetch(self):
        return {"local-test-key": key.public_key()}

    monkeypatch.setattr(EntraVerifier, "_fetch", fake_fetch)

    def access_token(**updates):
        t = int(time())
        return jwt.encode(
            {
                "iss": cfg.issuer,
                "aud": str(cfg.audience),
                "azp": str(cfg.client_id),
                "oid": str(cfg.user_id),
                "tid": str(cfg.tenant_id),
                "ver": "2.0",
                "scp": "Study.Read",
                "exp": t + 300,
                "nbf": t,
                "iat": t,
                **updates,
            },
            key,
            algorithm="RS256",
            headers={"kid": "local-test-key"},
        )

    return cfg, access_token


def test_entra_accepts_only_scoped_student_token(identity):
    cfg, issue = identity
    with TestClient(create_app(Settings(entra=cfg)), base_url="http://127.0.0.1:8765") as http:
        assert (
            http.get("/v1/sources", headers={"Authorization": f"Bearer {issue()}"}).status_code
            == 200
        )
        for changes in (
            {"aud": str(UUID(int=20))},
            {"iss": "https://example.invalid"},
            {"oid": str(UUID(int=21))},
            {"tid": str(UUID(int=22))},
            {"azp": str(UUID(int=23))},
            {"scp": "User.Read"},
            {"ver": "1.0"},
            {"exp": 1},
            {"scp": None},
        ):
            assert (
                http.get(
                    "/v1/sources", headers={"Authorization": f"Bearer {issue(**changes)}"}
                ).status_code
                == 401
            )
        assert http.get("/v1/sources").status_code == 401
        no_sig = jwt.encode({"aud": str(cfg.audience)}, key="", algorithm="none")
        assert (
            http.get("/v1/sources", headers={"Authorization": f"Bearer {no_sig}"}).status_code
            == 401
        )


def test_entra_incomplete_configuration_fails_closed(monkeypatch):
    monkeypatch.setenv("TALTECH_ENTRA_TENANT_ID", str(IDS[0]))
    with pytest.raises(ValueError, match="all four"):
        EntraSettings.from_env()
