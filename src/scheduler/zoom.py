"""Zoom meetings port. Dapier executes meeting operations without sending
Zoom OAuth credentials to the scheduler.

Meeting lifecycle mirrors the booking lifecycle — create with the calendar
event, move with the reschedule, delete with the cancellation — and the join
URL is the one artifact that escapes this module (onto the calendar event and
the booking's conference record). Meetings carry no secrets and no agenda.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from .dapier import DapierError, GrantDenied, InsufficientScope

class ZoomError(Exception):
    """Base class: the caller degrades or fails closed, never retries blind."""


class ZoomAuthLost(ZoomError):
    """Zoom refused the token: fail closed, keep records, reconnect."""


class ZoomUnavailable(ZoomError):
    """Zoom could not be reached or failed; the outcome may be unknown."""


# Granular Zoom scopes for the complete booking lifecycle.
REQUIRED_ZOOM_SCOPES = [
    "meeting:write:meeting",   # create the booking's meeting
    "meeting:update:meeting",  # move it on reschedule
    "meeting:delete:meeting",  # remove it on cancellation
]


@dataclass
class Meeting:
    id: str
    join_url: str


def _zoom_time(start: datetime) -> str:
    """Zoom expects ISO-8601; UTC with a Z suffix avoids timezone fields."""
    utc = start if start.tzinfo else start.replace(tzinfo=timezone.utc)
    return utc.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class ZoomPort:
    def create_meeting(self, *, topic: str, start: datetime, duration_min: int,
                       invitee_email: str = "") -> Meeting:
        raise NotImplementedError

    def update_meeting(self, meeting_id: str, *, start: datetime,
                       duration_min: int) -> None:
        raise NotImplementedError

    def delete_meeting(self, meeting_id: str) -> bool:
        raise NotImplementedError


class DapierZoomMeetings(ZoomPort):
    def __init__(self, dapier):
        self.dapier = dapier

    def _request(self, operation: str, **fields) -> dict:
        try:
            return self.dapier.zoom_request(operation, **fields)
        except (GrantDenied, InsufficientScope) as exc:
            raise ZoomAuthLost(str(exc)) from exc
        except DapierError as exc:
            raise ZoomUnavailable(str(exc)) from exc

    def create_meeting(self, *, topic: str, start: datetime, duration_min: int,
                       invitee_email: str = "") -> Meeting:
        response = self._request("create", topic=topic, start_time=_zoom_time(start),
                                 duration=int(duration_min))
        meeting = response.get("meeting") or {}
        if not meeting.get("id") or not meeting.get("join_url"):
            raise ZoomUnavailable("Dapier did not return a Zoom meeting")
        return Meeting(id=str(meeting["id"]), join_url=str(meeting["join_url"]))

    def update_meeting(self, meeting_id: str, *, start: datetime,
                       duration_min: int) -> None:
        response = self._request("update", meeting_id=str(meeting_id), start_time=_zoom_time(start),
                                 duration=int(duration_min))
        if response.get("updated") is not True:
            raise ZoomUnavailable("Dapier did not confirm the Zoom meeting update")

    def delete_meeting(self, meeting_id: str) -> bool:
        response = self._request("delete", meeting_id=str(meeting_id))
        deleted = response.get("deleted")
        if not isinstance(deleted, bool):
            raise ZoomUnavailable("Dapier did not confirm the Zoom meeting cancellation")
        return deleted


class InMemoryZoomMeetings(ZoomPort):
    """Deterministic test double: creation is observable, moves and deletes
    are recorded, and failures are injectable per operation."""

    def __init__(self):
        self.meetings: dict[str, Meeting] = {}
        self.updates: list[tuple[str, str]] = []
        self.deletes: list[str] = []
        self.fail_create: ZoomError | None = None
        self.fail_update: ZoomError | None = None
        self.fail_delete: ZoomError | None = None
        self.counter = 0

    def create_meeting(self, *, topic: str, start: datetime, duration_min: int,
                       invitee_email: str = "") -> Meeting:
        if self.fail_create:
            raise self.fail_create
        self.counter += 1
        meeting = Meeting(id=f"zm-{self.counter}", join_url=f"https://zoom.test/j/{self.counter}")
        self.meetings[meeting.id] = meeting
        return meeting

    def update_meeting(self, meeting_id: str, *, start: datetime,
                       duration_min: int) -> None:
        if self.fail_update:
            raise self.fail_update
        self.updates.append((meeting_id, _zoom_time(start)))

    def delete_meeting(self, meeting_id: str) -> bool:
        if self.fail_delete:
            raise self.fail_delete
        self.deletes.append(meeting_id)
        return self.meetings.pop(meeting_id, None) is not None
