import os
import stat
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from taltech_mcp.core import Course, Event, Unavailable
from taltech_mcp.http_app import create_app
from taltech_mcp.moodle import Moodle
from taltech_mcp.service import Settings, Student
from taltech_mcp.snapshot import collect, load_snapshot, write_snapshot

ROOT = Path(__file__).resolve().parents[1]
START = datetime.fromisoformat("2027-01-11T00:00:00+02:00")
END = datetime.fromisoformat("2027-02-01T00:00:00+02:00")
KEY = "synthetic-tests-only-key-do-not-use"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_all_sources_round_trip_without_network(monkeypatch, tmp_path):
    async def remote_courses(self):
        return [Course(id="1", title="Synthetic Moodle course")]

    async def remote_events(self, start, end):
        return [
            Event(
                id="demo",
                source="moodle",
                title="Synthetic deadline",
                kind="deadline",
                starts_at=start,
            )
        ]

    async def network_disabled(*args, **kwargs):
        pytest.fail("Offline mode contacted Moodle")

    monkeypatch.setattr(Moodle, "courses", remote_courses)
    monkeypatch.setattr(Moodle, "events", remote_events)
    live = Student(
        Settings(
            token="do-not-save-this-token",
            ois_path=ROOT / "fixtures/ois.example.json",
            calendar_path=ROOT / "fixtures/timetable.example.ics",
        )
    )
    snapshot = await collect(live, START, END)
    path = tmp_path / "data" / "student.json"
    write_snapshot(path, snapshot)
    assert load_snapshot(path) == snapshot
    assert "do-not-save-this-token" not in path.read_text()
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    monkeypatch.setattr(Moodle, "courses", network_disabled)
    monkeypatch.setattr(Moodle, "events", network_disabled)
    settings = Settings(token="still-configured", snapshot_path=path, api_key=KEY)
    headers = {"Authorization": f"Bearer {KEY}"}
    with TestClient(create_app(settings), base_url="http://127.0.0.1:8765") as http:
        r = http.get("/v1/sources", headers=headers).json()
        assert all(r[s]["mode"] == "local_snapshot_only" for s in ("moodle", "ois", "taltech"))
        assert r["moodle"]["configured"] is True
        assert http.get("/v1/moodle/courses", headers=headers).json()[0]["id"] == "1"
        assert http.get("/v1/ois/grades", headers=headers).json()[0]["value"] == "Pass"
        params = {"start": START.isoformat(), "end": END.isoformat()}
        assert len(http.get("/v1/taltech/events", headers=headers, params=params).json()) == 2
        params["end"] = "2027-02-02T00:00:00+02:00"
        assert http.get("/v1/taltech/events", headers=headers, params=params).status_code == 422


@pytest.mark.anyio
async def test_failed_replace_preserves_previous_snapshot(monkeypatch, tmp_path):
    live = Student(Settings(ois_path=ROOT / "fixtures/ois.example.json"))
    snapshot = await collect(live, START, END)
    path = tmp_path / "student.json"
    write_snapshot(path, snapshot)
    old = path.read_bytes()

    def failed(*args):
        raise OSError("synthetic filesystem error")

    monkeypatch.setattr("taltech_mcp.snapshot.os.replace", failed)
    with pytest.raises(Unavailable, match="previous snapshot was kept"):
        write_snapshot(path, snapshot)
    assert path.read_bytes() == old
    assert sorted(p.name for p in tmp_path.iterdir()) == ["student.json"]


def test_bad_snapshot_never_falls_back_to_live_source(tmp_path):
    path = tmp_path / "broken.json"
    path.write_text('{"schema_version":999}')
    with TestClient(
        create_app(Settings(snapshot_path=path, api_key=KEY)), base_url="http://127.0.0.1:8765"
    ) as http:
        r = http.get("/v1/sources", headers={"Authorization": f"Bearer {KEY}"})
        assert r.status_code == 503
        assert str(path) not in r.text
