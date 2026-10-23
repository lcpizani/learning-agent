"""The plan's sessions as an iCalendar file, so the learner's own calendar reminds them.

The app runs only while someone uses it, so it cannot send reminders itself.
A calendar file can: every upcoming session becomes an event at the learner's
study time with a reminder, and says that the check-in follows the next day.
Times are written in UTC, so any calendar app reads them without time zone data.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

from app.domain.clock import zone
from app.schemas import PlanContent

PRODUCT = "-//Learning Agent//Plan sessions//EN"
REMINDER_MINUTES = 15
PENDING = ("scheduled", "moved")


def _text(value: str) -> str:
    """Escape a TEXT value (RFC 5545, 3.3.11)."""
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\\n").replace("\n", "\\n")


def _fold(line: str) -> str:
    """Fold a content line at 75 octets, never inside a UTF-8 character (RFC 5545, 3.1)."""
    out, current = [], b""
    for char in line:
        encoded = char.encode()
        limit = 75 if not out else 74  # continuation lines start with a space
        if len(current) + len(encoded) > limit:
            out.append(current.decode())
            current = b""
        current += encoded
    out.append(current.decode())
    return "\r\n ".join(out)


def _utc(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def plan_calendar(*, plan_id: str, title: str, content: PlanContent, today: date, timezone: str, study_time: time,
                  now: datetime, app_url: str = "") -> str:
    """Every session from today on, at the learner's study time, as one VCALENDAR."""
    tz = zone(timezone)
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:{PRODUCT}", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
             f"X-WR-CALNAME:{_text(title)}"]
    for module in content.modules:
        if module.known:
            continue
        for number, session in enumerate(module.sessions, start=1):
            if session.status not in PENDING or session.date < today:
                continue
            start = datetime.combine(session.date, study_time, tzinfo=tz)
            note = (f"Session {number} of {len(module.sessions)}: {module.goal}\n"
                    f"Your check-in for this session comes the next day in the app.")
            if app_url:
                note += f"\nOpen your plan: {app_url}"
            lines += [
                "BEGIN:VEVENT",
                f"UID:{session.id}.{plan_id}@learning-agent",
                f"DTSTAMP:{_utc(now)}",
                f"DTSTART:{_utc(start)}",
                f"DTEND:{_utc(start + timedelta(minutes=session.minutes))}",
                f"SUMMARY:{_text(f'Study: {module.title}')}",
                f"DESCRIPTION:{_text(note)}",
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                f"DESCRIPTION:{_text(f'Study: {module.title}')}",
                f"TRIGGER:-PT{REMINDER_MINUTES}M",
                "END:VALARM",
                "END:VEVENT",
            ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"
