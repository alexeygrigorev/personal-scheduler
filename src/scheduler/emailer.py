"""Outbound email port (spec section 12).

Two separated responsibilities: the calendar provider sends the actual
invitation and meeting updates; this capability sends the application
confirmation, secure management links, and reminders. A failed email never
cancels a confirmed meeting — delivery retries while the booking stands.
"""

from __future__ import annotations

import html as html_lib
import re

_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_TRAILING_PUNCT = ".,;:!?"
_BRACKET_PAIRS = {")": "(", "]": "[", "}": "{"}


def _split_url_trailing(raw_url: str) -> tuple[str, str]:
    url = raw_url
    trailing: list[str] = []
    while url:
        last = url[-1]
        if last in _TRAILING_PUNCT:
            trailing.append(last)
            url = url[:-1]
            continue
        opener = _BRACKET_PAIRS.get(last)
        if opener and url.count(last) > url.count(opener):
            trailing.append(last)
            url = url[:-1]
            continue
        break
    return url, "".join(reversed(trailing))


def _linkify_and_escape_line(line: str) -> str:
    parts: list[str] = []
    cursor = 0
    for match in _URL_RE.finditer(line):
        start, end = match.span()
        if start > cursor:
            parts.append(html_lib.escape(line[cursor:start], quote=True))
        url, trailing = _split_url_trailing(match.group(0))
        if url:
            escaped_url = html_lib.escape(url, quote=True)
            parts.append(f'<a href="{escaped_url}">{escaped_url}</a>')
        if trailing:
            parts.append(html_lib.escape(trailing, quote=True))
        cursor = end
    if cursor < len(line):
        parts.append(html_lib.escape(line[cursor:], quote=True))
    return "".join(parts)


def plain_text_to_html(text: str) -> str:
    """Convert plain-text mail body to HTML (<p>, <br>, clickable links, escaped, no wraps)."""
    if not text:
        return ""
    normalized = str(text).replace("\r\n", "\n").replace("\r", "\n")
    trimmed = normalized.strip("\n")
    if not trimmed:
        return "<p></p>"
    paragraphs = re.split(r"\n(?:[ \t]*\n)+", trimmed)
    return "\n".join(
        f"<p>{'<br>'.join(_linkify_and_escape_line(line) for line in p.split('\n'))}</p>"
        for p in paragraphs
    )


class EmailError(Exception):
    pass


class EmailPort:
    def send(self, *, to: str, subject: str, text: str, reply_to: str = "") -> str:
        """Deliver one message; return a provider message id. Raises
        EmailError on transient or permanent failure (the worker retries)."""
        raise NotImplementedError


class InMemoryEmailPort(EmailPort):
    """Test double: an inspectable outbox with failure injection."""

    def __init__(self):
        self.outbox: list[dict] = []
        self.fail_next: int = 0
        self.fail_recipients: set[str] = set()

    def send(self, *, to: str, subject: str, text: str, reply_to: str = "") -> str:
        if self.fail_next > 0 or to in self.fail_recipients:
            if self.fail_next > 0:
                self.fail_next -= 1
            raise EmailError(f"injected delivery failure for {to}")
        message_id = f"msg-{len(self.outbox) + 1}"
        self.outbox.append({"to": to, "subject": subject, "text": text,
                            "reply_to": reply_to, "id": message_id})
        return message_id


class SesEmailPort(EmailPort):
    def __init__(self, sender: str, region: str = "eu-west-1"):
        import boto3
        self.sender = sender
        self.client = boto3.client("ses", region_name=region)

    def send(self, *, to: str, subject: str, text: str, reply_to: str = "", html: str = "") -> str:
        body: dict[str, dict[str, str]] = {}
        if text:
            body["Text"] = {"Data": text, "Charset": "UTF-8"}
        resolved_html = html or (plain_text_to_html(text) if text else "")
        if resolved_html:
            body["Html"] = {"Data": resolved_html, "Charset": "UTF-8"}
        try:
            response = self.client.send_email(
                Source=self.sender,
                Destination={"ToAddresses": [to]},
                Message={"Subject": {"Data": subject, "Charset": "UTF-8"},
                         "Body": body},
                ReplyToAddresses=[reply_to] if reply_to else [],
            )
            return response["MessageId"]
        except Exception as exc:
            raise EmailError(f"ses delivery failed: {exc}") from exc


def confirmation_subject(event_title: str) -> str:
    return f"Confirmed: {event_title}"


def render_confirmation(*, event_title: str, start_human: str, duration_min: int,
                        timezone_name: str, joining: str, manage_url: str,
                        reference: str) -> str:
    return (
        f"Your booking is confirmed.\n\n"
        f"Event: {event_title}\n"
        f"When: {start_human} ({timezone_name}), {duration_min} minutes\n"
        f"Joining: {joining}\n"
        f"Reference: {reference}\n\n"
        f"Manage or cancel your booking here:\n{manage_url}\n"
    )


def render_host_notice(*, event_title: str, start_human: str, invitee_name: str,
                       invitee_email: str, agenda: str) -> str:
    lines = [f"New booking: {event_title}", f"When: {start_human}",
             f"Invitee: {invitee_name} <{invitee_email}>"]
    if agenda:
        lines.append(f"Agenda:\n{agenda}")
    return "\n".join(lines) + "\n"
