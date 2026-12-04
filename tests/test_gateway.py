import os
import sys
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from taltech_mcp.http_app import create_app
from taltech_mcp.moodle import MOODLE_URL, Moodle
from taltech_mcp.service import Settings

ROOT = Path(__file__).resolve().parents[1]
KEY = "synthetic-tests-only-key-do-not-use"
HEADERS = {"Authorization": f"Bearer {KEY}"}
RANGE = {"start": "2027-01-11T00:00:00+02:00", "end": "2027-02-01T00:00:00+02:00"}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def client():
    app = create_app(
        Settings(
            ois_path=ROOT / "fixtures/ois.example.json",
            calendar_path=ROOT / "fixtures/timetable.example.ics",
            api_key=KEY,
        )
    )
    with TestClient(app, base_url="http://127.0.0.1:8765") as session:
        yield session


def test_rest_auth_and_routes(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/v1/ois/grades").status_code == 401
    assert client.get("/v1/ois/grades", headers=HEADERS).json()[0]["value"] == "Pass"
    assert client.get("/v1/ois/courses", headers=HEADERS).json()[0]["id"] == "EXAMPLE101"
    assert client.get("/v1/ois/events", params=RANGE, headers=HEADERS).json()[0]["kind"] == "exam"
    assert client.post("/v1/ois/grades", headers=HEADERS).status_code == 405
    assert (
        client.get("/v1/ois/grades", headers={**HEADERS, "Host": "invalid.test"}).status_code == 400
    )
    assert (
        client.get(
            "/v1/ois/grades", headers={**HEADERS, "Origin": "https://invalid.test"}
        ).status_code
        == 403
    )
    assert client.get("/v1/moodle/courses", headers=HEADERS).status_code == 503
    assert "/v1/{source}/courses" in client.get("/openapi.json", headers=HEADERS).json()["paths"]


def test_calendar_recurrence_and_bounds(client):
    r = client.get("/v1/taltech/events", headers=HEADERS, params=RANGE)
    assert r.status_code == 200, r.text
    rows = r.json()
    assert len(rows) == 2  # weekly x3, one EXDATE
    assert [row["starts_at"][:10] for row in rows] == ["2027-01-11", "2027-01-25"]
    assert rows[0]["location"] == "DEMO-2"
    assert r.headers["cache-control"] == "no-store"
    backwards = {"start": RANGE["end"], "end": RANGE["start"]}
    assert client.get("/v1/taltech/events", params=backwards, headers=HEADERS).status_code == 422


def test_mcp_streamable_http(client):
    init = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    }
    assert client.post("/mcp/", json=init).status_code == 401
    headers = {**HEADERS, "Accept": "application/json, text/event-stream"}
    response = client.post("/mcp/", json=init, headers=headers)
    assert response.status_code == 200, response.text
    version = response.json()["result"]["protocolVersion"]
    response = client.post(
        "/mcp/",
        headers={**headers, "MCP-Protocol-Version": version},
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    )
    assert response.status_code == 200, response.text
    tools = response.json()["result"]["tools"]
    assert {t["name"] for t in tools} == {
        "student_events",
        "student_sources",
        "student_grades",
        "student_courses",
    }
    assert all(t["annotations"]["readOnlyHint"] for t in tools)
    response = client.post(
        "/mcp/",
        headers={**headers, "MCP-Protocol-Version": version},
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "student_courses", "arguments": {"source": "ois"}},
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert not result.get("isError")
    assert "EXAMPLE101" in str(result)


@pytest.mark.anyio
async def test_mcp_stdio_roundtrip():
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "taltech_mcp", "stdio"],
        cwd=str(ROOT),
        env={**os.environ, "TALTECH_OIS_JSON": str(ROOT / "fixtures/ois.example.json")},
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            assert "student_grades" in {t.name for t in (await session.list_tools()).tools}
            res = await session.call_tool("student_grades", {})
            assert not res.isError
            assert "Pass" in str(res.structuredContent)


@pytest.mark.anyio
async def test_moodle_uses_only_current_user_and_body_token(monkeypatch):
    original = httpx.AsyncClient
    calls = []

    async def handler(req):
        calls.append(req)
        assert str(req.url) == MOODLE_URL
        fields = parse_qs(req.content.decode())
        assert fields["wstoken"] == ["synthetic-local-token"]
        op = fields["wsfunction"][0]
        if op == "core_webservice_get_site_info":
            return httpx.Response(200, json={"userid": 42, "firstname": "Do not return"})
        assert op == "core_enrol_get_users_courses"
        assert fields["userid"] == ["42"]
        return httpx.Response(200, json=[{"id": 7, "fullname": "Test course", "shortname": "T7"}])

    def mocked(**kwargs):
        assert kwargs["follow_redirects"] is False
        return original(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr("taltech_mcp.moodle.httpx.AsyncClient", mocked)
    assert [(c.id, c.code) for c in await Moodle("synthetic-local-token").courses()] == [
        ("7", "T7")
    ]
    assert len(calls) == 2


@pytest.mark.anyio
@pytest.mark.parametrize("reply", ["redirect", "moodle_denied", "oversized"])
async def test_moodle_does_not_follow_redirect_or_leak_upstream_errors(monkeypatch, reply):
    from taltech_mcp.core import LIMIT_BYTES, Unavailable

    original = httpx.AsyncClient
    requests = []

    async def handler(req):
        requests.append(req)
        if reply == "redirect":
            return httpx.Response(302, headers={"Location": "https://invalid.test/"})
        if reply == "oversized":
            return httpx.Response(200, content=b"x" * (LIMIT_BYTES + 1))
        return httpx.Response(200, json={"exception": "forbidden", "message": "synthetic secret"})

    monkeypatch.setattr(
        "taltech_mcp.moodle.httpx.AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(handler), **kw),
    )
    with pytest.raises(Unavailable, match="authorized read data") as exc:
        await Moodle("synthetic secret").courses()
    assert "synthetic secret" not in str(exc.value)
    assert len(requests) == 1


def test_http_requires_strong_key():
    with pytest.raises(ValueError, match="TALTECH_API_KEY"):
        create_app(Settings(api_key="too-short"))


def test_import_rejects_mismatched_source(tmp_path):
    path = tmp_path / "snapshot.json"
    raw = (
        (ROOT / "fixtures/ois.example.json")
        .read_text()
        .replace('"source":"ois"', '"source":"moodle"')
    )
    path.write_text(raw)
    with TestClient(
        create_app(Settings(ois_path=path, api_key=KEY)), base_url="http://127.0.0.1:8765"
    ) as c:
        response = c.get("/v1/ois/events", headers=HEADERS, params=RANGE)
    assert response.status_code == 503
    assert str(path) not in response.text


@pytest.mark.anyio
async def test_moodle_upcoming_events_filtered_and_normalized(monkeypatch):
    from datetime import UTC, datetime

    monday = datetime(2027, 1, 11, 12, tzinfo=UTC)
    friday = datetime(2027, 1, 15, 12, tzinfo=UTC)

    async def event_response(self, operation, **params):
        assert operation == "core_calendar_get_calendar_upcoming_view"
        assert not params
        return {
            "events": [
                {"id": 2, "name": "Boundary", "timestart": friday.timestamp()},
                {
                    "id": 1,
                    "name": "Synthetic due date",
                    "timestart": monday.timestamp(),
                    "course": {"id": 42},
                    "eventtype": "due",
                    "description": "omitted",
                },
            ]
        }

    monkeypatch.setattr(Moodle, "_read", event_response)
    rows = await Moodle("synthetic-local-token").events(monday, friday)
    assert [(e.id, e.kind, e.course_id) for e in rows] == [("1", "deadline", "42")]
    assert "description" not in rows[0].model_dump()
