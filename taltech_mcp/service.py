import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal

from .core import Course, Event, Grade, window
from .entra import EntraSettings
from .imports import ois_snapshot, timetable
from .moodle import Moodle

CourseSource = Literal["moodle", "ois"]

LINKS = {
    "moodle": "https://moodle.taltech.ee/",
    "ois": "https://ois2.ttu.ee/",
    "student_portal": "https://student.taltech.ee/",
    "timetable": "https://tunniplaan.taltech.ee/#/public",
}


@dataclass(frozen=True)
class Settings:
    token: str | None = field(default=None, repr=False)
    ois_path: Path | None = None
    calendar_path: Path | None = None
    api_key: str | None = field(default=None, repr=False)
    entra: EntraSettings | None = None

    @classmethod
    def from_env(cls):
        ois = os.getenv("TALTECH_OIS_JSON")
        calendar = os.getenv("TALTECH_TIMETABLE_ICS")
        return cls(
            token=os.getenv("TALTECH_MOODLE_TOKEN") or None,
            ois_path=Path(ois) if ois else None,
            calendar_path=Path(calendar) if calendar else None,
            api_key=os.getenv("TALTECH_API_KEY") or None,
            entra=EntraSettings.from_env(),
        )


class Student:
    def __init__(self, config: Settings):
        self.config = config
        self.moodle = Moodle(config.token)

    def sources(self) -> dict:
        return {
            "moodle": {"configured": bool(self.config.token), "mode": "authorized_read_rpc"},
            "ois": {"configured": self.config.ois_path is not None, "mode": "local_snapshot"},
            "taltech": {"configured": self.config.calendar_path is not None, "mode": "local_ics"},
        }

    async def courses(self, source: CourseSource) -> list[Course]:
        if source == "moodle":
            return await self.moodle.courses()
        return ois_snapshot(self.config.ois_path).courses

    def grades(self) -> list[Grade]:
        return ois_snapshot(self.config.ois_path).grades

    async def events(
        self, source: Literal["moodle", "ois", "taltech"], start: datetime, end: datetime
    ) -> list[Event]:
        window(start, end)
        if source == "moodle":
            return await self.moodle.events(start, end)
        if source == "taltech":
            return timetable(self.config.calendar_path, start, end)
        return sorted(
            (e for e in ois_snapshot(self.config.ois_path).events if start <= e.starts_at < end),
            key=lambda e: e.starts_at,
        )
