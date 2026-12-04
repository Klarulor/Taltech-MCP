import json
from datetime import UTC, datetime

import httpx

from .core import LIMIT_BYTES, Course, Event, Unavailable

MOODLE_URL = "https://moodle.taltech.ee/webservice/rest/server.php"
READ_OPERATIONS = {
    "core_webservice_get_site_info",
    "core_enrol_get_users_courses",
    "core_calendar_get_calendar_upcoming_view",
}


class Moodle:
    def __init__(self, token: str | None) -> None:
        self.token = token

    async def _read(self, operation: str, **params):
        if operation not in READ_OPERATIONS:
            raise ValueError("Unsupported read operation")
        if not self.token:
            raise Unavailable("Moodle disabled: an authorized service token is required")
        try:
            async with httpx.AsyncClient(
                follow_redirects=False, trust_env=False, timeout=10.0
            ) as client:
                # The public gateway exposes GET only. Moodle accepts its REST read RPC
                # as form-encoded POST, avoiding service tokens in request URLs.
                async with client.stream(
                    "POST",
                    MOODLE_URL,
                    data={
                        "wstoken": self.token,
                        "wsfunction": operation,
                        "moodlewsrestformat": "json",
                        **params,
                    },
                ) as response:
                    response.raise_for_status()
                    payload = bytearray()
                    async for chunk in response.aiter_bytes():
                        payload.extend(chunk)
                        if len(payload) > LIMIT_BYTES:
                            raise ValueError
            result = json.loads(payload)
            if isinstance(result, dict) and ("exception" in result or "errorcode" in result):
                raise ValueError
            return result
        except (httpx.HTTPError, ValueError):
            raise Unavailable("Moodle did not return authorized read data") from None

    async def courses(self) -> list[Course]:
        site = await self._read("core_webservice_get_site_info")
        try:
            user_id = site["userid"]
            if type(user_id) is not int or user_id < 1:
                raise ValueError
            items = await self._read("core_enrol_get_users_courses", userid=user_id)
            if not isinstance(items, list):
                raise ValueError
            return [
                Course(
                    id=str(row["id"]),
                    title=row["fullname"],
                    code=row.get("shortname") or None,
                )
                for row in items
            ]
        except (KeyError, TypeError, ValueError):
            raise Unavailable("Unexpected Moodle course format") from None

    async def events(self, start: datetime, end: datetime) -> list[Event]:
        # Moodle returns its configured upcoming view, not a complete date range.
        result = await self._read("core_calendar_get_calendar_upcoming_view")
        try:
            rows = result["events"]
            if not isinstance(rows, list):
                raise ValueError
            output = []
            for row in rows:
                begins = datetime.fromtimestamp(row["timestart"], UTC)
                if start <= begins < end:
                    course_id = row.get("courseid") or (row.get("course") or {}).get("id")
                    output.append(
                        Event(
                            id=str(row["id"]),
                            source="moodle",
                            title=row["name"],
                            kind="deadline"
                            if row.get("eventtype") in {"due", "close"}
                            else "calendar",
                            starts_at=begins,
                            course_id=str(course_id) if course_id else None,
                        )
                    )
            output.sort(key=lambda event: event.starts_at)
            return output
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            raise Unavailable("Unexpected Moodle calendar format") from None
