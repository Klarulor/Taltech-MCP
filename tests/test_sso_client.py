from concurrent.futures import ThreadPoolExecutor
from time import sleep
from uuid import UUID

import httpx
import pytest

from taltech_mcp.entra import EntraSettings
from taltech_mcp.sso_client import (
    Callback,
    LoginError,
    LoopbackServer,
    gateway_report,
    obtain_access_token,
    receive_code,
)


def test_real_loopback_callback_requires_matching_state_and_host():
    with LoopbackServer(("127.0.0.1", 0), Callback) as server, ThreadPoolExecutor(1) as pool:
        result = pool.submit(receive_code, server, "synthetic-state", 5)
        for _ in range(50):
            if getattr(server, "expected_state", None):
                break
            sleep(0.01)
        base = f"http://127.0.0.1:{server.server_port}"
        host = {"Host": f"localhost:{server.server_port}"}
        with httpx.Client(trust_env=False) as browser:
            assert browser.get(base + "/callback?code=x&state=synthetic-state").status_code == 404
            assert (
                browser.get(base + "/callback?code=x&state=wrong", headers=host).status_code == 400
            )
            duplicate = "/callback?code=x&code=y&state=synthetic-state"
            assert browser.get(base + duplicate, headers=host).status_code == 400
            reply = browser.get(
                base + "/callback?code=synthetic-code&state=synthetic-state", headers=host
            )
            assert reply.status_code == 200 and "synthetic-code" not in reply.text
        assert result.result()["code"] == "synthetic-code"


def test_sdk_exchange_and_no_token_output(monkeypatch, capsys):
    config = EntraSettings(*(UUID(int=n) for n in range(1, 5)))

    class FakeMSAL:
        def initiate_auth_code_flow(self, scopes, redirect_uri, response_mode):
            assert scopes == [f"api://{config.audience}/Study.Read"]
            assert redirect_uri.startswith("http://localhost:") and redirect_uri.endswith(
                "/callback"
            )
            assert response_mode == "query"
            return {
                "auth_uri": f"https://login.microsoftonline.com/{config.tenant_id}/oauth2/v2.0/authorize?code_challenge=synthetic",
                "state": "expected",
            }

        def acquire_token_by_auth_code_flow(self, flow, result):
            assert flow["state"] == result["state"]
            return {"access_token": "must-not-be-printed"}

    monkeypatch.setattr(
        "taltech_mcp.sso_client.receive_code",
        lambda _, state: {"state": state, "code": "synthetic-code"},
    )
    assert obtain_access_token(FakeMSAL(), config, 0) == "must-not-be-printed"
    output = capsys.readouterr().out
    assert "login.microsoftonline.com" in output
    assert "must-not-be-printed" not in output
    assert "synthetic-code" not in output


def test_rejects_non_microsoft_login_url():
    config = EntraSettings(*(UUID(int=n) for n in range(1, 5)))

    class InvalidProvider:
        def initiate_auth_code_flow(self, *args, **kwargs):
            return {"auth_uri": "https://not-microsoft.invalid/", "state": "synthetic"}

    with pytest.raises(LoginError, match="expected tenant"):
        obtain_access_token(InvalidProvider(), config, 0)


def test_source_check_keeps_token_and_data_off_stdout(monkeypatch):
    original = httpx.Client
    paths = []

    def handler(req):
        paths.append(req.url.path)
        assert req.headers["authorization"] == "Bearer synthetic-access-token"
        assert req.url.host == "127.0.0.1"
        if req.url.path == "/v1/moodle/courses":
            return httpx.Response(200, json=[{"title": "do not show course data"}])
        return httpx.Response(
            200, json={"moodle": {"configured": True}, "ois": {"configured": False}}
        )

    monkeypatch.setattr(
        "taltech_mcp.sso_client.httpx.Client",
        lambda **kw: original(transport=httpx.MockTransport(handler), **kw),
    )
    report = gateway_report("synthetic-access-token", 8765, True)
    assert paths == ["/v1/sources", "/v1/moodle/courses"]
    assert report["moodle_read_status"] == 200
    assert "course data" not in str(report)
    assert "synthetic-access-token" not in str(report)
