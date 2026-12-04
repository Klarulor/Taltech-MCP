from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

LIMIT_BYTES = 2 * 1024 * 1024
Source = Literal["moodle", "ois", "taltech"]
Kind = Literal["deadline", "exam", "class", "calendar"]
Short = Annotated[str, Field(min_length=1, max_length=400)]


class Unavailable(Exception):
    """Provider isn't configured or cannot safely return its data."""


class InvalidInput(Exception):
    """A public argument is invalid and safe to show to the caller."""


class Course(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Short
    title: Short
    code: Short | None = None


class Grade(BaseModel):
    model_config = ConfigDict(extra="forbid")
    course_id: Short
    label: Short
    value: Short


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Short
    source: Source
    title: Short
    kind: Kind
    starts_at: AwareDatetime
    ends_at: AwareDatetime | None = None
    course_id: Short | None = None
    location: Short | None = None
    all_day: bool = False

    @model_validator(mode="after")
    def check_end(self):
        if self.ends_at is not None and self.ends_at < self.starts_at:
            raise ValueError("ends_at must not precede starts_at")
        return self


def bounded_read(path: Path) -> bytes:
    try:
        # Regular files only; no devices, sockets, or FIFOs.
        if not path.is_file():
            raise ValueError
        with path.open("rb") as f:
            data = f.read(LIMIT_BYTES + 1)
        if len(data) > LIMIT_BYTES:
            raise ValueError
        return data
    except (OSError, ValueError):
        raise Unavailable("Import unavailable or exceeds 2 MiB") from None


def window(start: datetime, end: datetime) -> None:
    if (
        start.utcoffset() is None
        or end.utcoffset() is None
        or end <= start
        or (end - start).total_seconds() > 90 * 86400
    ):
        raise InvalidInput("Use timezone-aware timestamps and a positive window up to 90 days")
