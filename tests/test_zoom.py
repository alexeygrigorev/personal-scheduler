"""Zoom lifecycle over the meeting-only Dapier API."""
import io
import json
import urllib.error
import urllib.request
from datetime import datetime, timezone

import pytest

from scheduler.dapier import HttpDapierClient
from scheduler.zoom import (DapierZoomMeetings, InMemoryZoomMeetings, Meeting,
                            ZoomAuthLost, ZoomError, ZoomUnavailable, _zoom_time)


NOW = datetime(2026, 10, 6, 9, 0, tzinfo=timezone.utc)
BROKER = "https://dapier.test/api/agent/connections/zoom-api/zoom-meetings/"


class Identity:
    def bearer(self):
        return "dap_scheduler"


def _port(monkeypatch, responses, calls=None):
    responses = iter(responses)

    def fake_urlopen(request, timeout):
        if calls is not None:
            calls.append(request)
        status, payload = next(responses)
        body = io.BytesIO(json.dumps(payload).encode())
        if status >= 400:
            raise urllib.error.HTTPError(request.full_url, status, "err", {}, body)
        return body

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return DapierZoomMeetings(HttpDapierClient("https://dapier.test", "personal-scheduler",
                                            identity=Identity()))


def test_zoom_time_is_utc_suffix_form():
    assert _zoom_time(NOW) == "2026-10-06T09:00:00Z"
    assert _zoom_time(datetime(2026, 10, 6, 9, 0)) == "2026-10-06T09:00:00Z"


def test_create_requests_only_the_meeting_broker(monkeypatch):
    calls = []
    port = _port(monkeypatch, [(200, {"meeting": {
        "id": 987654, "join_url": "https://zoom.test/j/987",
    }})], calls)
    meeting = port.create_meeting(topic="Chat: Ada", start=NOW, duration_min=30,
                                  invitee_email="ada@example.com")
    assert meeting == Meeting(id="987654", join_url="https://zoom.test/j/987")
    request, = calls
    assert request.full_url == BROKER + "create"
    assert request.get_method() == "POST"
    assert json.loads(request.data) == {
        "agent": "personal-scheduler", "start_time": "2026-10-06T09:00:00Z",
        "duration": 30, "topic": "Chat: Ada",
    }
    assert request.get_header("Authorization") == "Bearer dap_scheduler"


@pytest.mark.parametrize(("status", "error"), [
    (401, ZoomAuthLost), (403, ZoomAuthLost), (409, ZoomAuthLost),
    (404, ZoomUnavailable), (429, ZoomUnavailable), (500, ZoomUnavailable),
])
def test_failure_taxonomy_maps_broker_http_codes(monkeypatch, status, error):
    port = _port(monkeypatch, [(status, {})])
    with pytest.raises(error):
        port.delete_meeting("42")


def test_update_and_delete_target_existing_recorded_id(monkeypatch):
    calls = []
    port = _port(monkeypatch, [(200, {"updated": True}), (200, {"deleted": True}),
                               (200, {"deleted": False})], calls)
    port.update_meeting("42", start=NOW, duration_min=60)
    assert port.delete_meeting("42") is True
    assert port.delete_meeting("42") is False
    assert [request.full_url for request in calls] == [
        BROKER + "update", BROKER + "delete", BROKER + "delete",
    ]
    assert [json.loads(request.data)["meeting_id"] for request in calls] == ["42"] * 3
    assert json.loads(calls[0].data)["start_time"] == "2026-10-06T09:00:00Z"


def test_memory_double_records_moves_and_deletes():
    zoom = InMemoryZoomMeetings()
    meeting = zoom.create_meeting(topic="t", start=NOW, duration_min=30)
    assert meeting.id == "zm-1"
    zoom.update_meeting(meeting.id, start=NOW, duration_min=45)
    assert zoom.updates == [("zm-1", "2026-10-06T09:00:00Z")]
    assert zoom.delete_meeting(meeting.id) is True
    assert zoom.delete_meeting(meeting.id) is False
    zoom.fail_create = ZoomUnavailable("down")
    with pytest.raises(ZoomError):
        zoom.create_meeting(topic="t", start=NOW, duration_min=30)
