"""Owner-only, versioned storage for normalized student records; never credentials."""

import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, model_validator

from .core import LIMIT_BYTES, Course, Event, Grade, Source, Unavailable, bounded_read


class Snapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1
    collected_at: AwareDatetime
    coverage_start: AwareDatetime
    coverage_end: AwareDatetime
    sources: set[Source]
    courses: dict[Literal["moodle", "ois"], list[Course]]
    grades: list[Grade]
    events: list[Event]

    @model_validator(mode="after")
    def check_coverage(self):
        if (
            not self.sources
            or self.coverage_end <= self.coverage_start
            or not self.courses.keys() <= self.sources
            or (self.grades and "ois" not in self.sources)
            or any(
                e.source not in self.sources
                or not self.coverage_start <= e.starts_at < self.coverage_end
                for e in self.events
            )
        ):
            raise ValueError("Invalid snapshot coverage or source")
        return self


def load_snapshot(path: Path) -> Snapshot:
    try:
        return Snapshot.model_validate_json(bounded_read(path))
    except ValueError:
        raise Unavailable("Stored snapshot is invalid or has an unsupported version") from None


def write_snapshot(path: Path, snapshot: Snapshot) -> None:
    data = (snapshot.model_dump_json(indent=2) + "\n").encode()
    if len(data) > LIMIT_BYTES:
        raise Unavailable("Snapshot exceeds 2 MiB; choose a smaller window")
    temp = None
    try:
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".taltech-", delete=False) as f:
            temp = Path(f.name)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
        temp = None
    except OSError:
        raise Unavailable("Could not save snapshot; any previous snapshot was kept") from None
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


async def collect(student, start: datetime, end: datetime) -> Snapshot:
    if student.config.snapshot_path is not None:
        raise Unavailable("Unset TALTECH_SNAPSHOT_JSON to collect a fresh snapshot")
    status = student.sources()
    sources = {s for s, attrs in status.items() if attrs["configured"]}
    if not sources:
        raise Unavailable("No sources configured; choose an authorized source or synthetic inputs")
    courses = {}
    events = []
    for source in ("moodle", "ois", "taltech"):
        if source not in sources:
            continue
        if source in ("moodle", "ois"):
            courses[source] = await student.courses(source)
        events.extend(await student.events(source, start, end))
    return Snapshot(
        collected_at=datetime.now(UTC),
        coverage_start=start,
        coverage_end=end,
        sources=sources,
        courses=courses,
        grades=student.grades() if "ois" in sources else [],
        events=sorted(events, key=lambda e: e.starts_at),
    )
