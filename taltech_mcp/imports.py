from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from icalendar import Calendar
from pydantic import BaseModel, ConfigDict, Field
from recurring_ical_events import of

from .core import Course, Event, Grade, Unavailable, bounded_read

TALLINN = ZoneInfo("Europe/Tallinn")


class OisSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: int = Field(ge=1, le=1)
    courses: list[Course] = Field(default_factory=list, max_length=500)
    grades: list[Grade] = Field(default_factory=list, max_length=1000)
    events: list[Event] = Field(default_factory=list, max_length=2000)


def ois_snapshot(path: Path | None) -> OisSnapshot:
    if path is None:
        raise Unavailable("ÕIS disabled: provide a local, normalized JSON snapshot")
    try:
        snapshot = OisSnapshot.model_validate_json(bounded_read(path))
        if any(event.source != "ois" for event in snapshot.events):
            raise ValueError
        return snapshot
    except ValueError:
        raise Unavailable("Invalid ÕIS snapshot; check the example schema") from None


def date_time(value: datetime | date) -> datetime:
    if isinstance(value, datetime):
        return value if value.utcoffset() is not None else value.replace(tzinfo=TALLINN)
    return datetime.combine(value, time.min, TALLINN)


def timetable(path: Path | None, start: datetime, end: datetime) -> list[Event]:
    if path is None:
        raise Unavailable("TalTech timetable disabled: provide a local iCalendar file")
    data = bounded_read(path)
    try:
        calendar = Calendar.from_ical(data)
        # Disallow very dense recurrences in the local import.
        for component in calendar.walk("VEVENT"):
            rule = component.get("RRULE")
            if rule is not None and (
                not isinstance(rule, dict)
                or str(rule.get("FREQ", [""])[0]).upper()
                not in {"DAILY", "WEEKLY", "MONTHLY", "YEARLY"}
                or any(k in rule for k in ("BYSECOND", "BYMINUTE", "BYHOUR"))
            ):
                raise ValueError
        output = []
        for component in of(calendar).between(start, end):
            if str(component.get("STATUS", "")).upper() == "CANCELLED":
                continue
            raw = component.decoded("DTSTART")
            begins = date_time(raw)
            if not start <= begins < end:
                continue
            stop = component.decoded("DTEND") if "DTEND" in component else None
            output.append(
                Event(
                    id=f"{str(component['UID'])[:340]}:{begins.isoformat()}",
                    source="taltech",
                    title=str(component["SUMMARY"])[:400],
                    kind="class",
                    starts_at=begins,
                    ends_at=date_time(stop) if stop is not None else None,
                    location=str(component.get("LOCATION", ""))[:400] or None,
                    all_day=not isinstance(raw, datetime),
                )
            )
            if len(output) > 2000:
                raise ValueError
        return sorted(output, key=lambda event: event.starts_at)
    except (KeyError, ValueError, TypeError, OverflowError):
        raise Unavailable("Invalid or unsupported TalTech iCalendar file") from None
