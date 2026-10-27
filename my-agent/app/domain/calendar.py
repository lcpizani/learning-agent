"""The plan's sessions as an iCalendar file, so the learner's own calendar reminds them.

The app runs only while someone uses it, so it cannot send reminders itself.
A calendar file can: every upcoming session becomes an event at the learner's
study time with a reminder, lists what to watch or read with its link (calendar
apps make links in the notes clickable), and says that the check-in follows the next day.
Times are written in UTC, so any calendar app reads them without time zone data.
Each event's UID is the session's, and SEQUENCE is the plan version, so adding the file
again updates moved sessions; skipped ones are sent as cancelled. A session dropped from
the plan entirely is not in the file, so its old event stays until the learner deletes it.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime, time, timedelta

from app.domain.clock import zone
from app.schemas import Module, PlanContent, Session, SourceItem

PRODUCT = "-//Learning Agent//Plan sessions//EN"
REMINDER_MINUTES = 15
PENDING = ("scheduled", "moved")
CANCELLED = ("skipped",)


def _text(value: str) -> str:
    """Escape a TEXT value (RFC 5545, 3.3.11)."""
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\\n").replace("\r", "\\n").replace("\n", "\\n")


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


def _resources(module: Module, session: Session, items: Mapping[str, SourceItem]) -> list[str]:
    """One line per thing to study in this session: the session's own picks, else the module's core resources."""
    ids = session.resource_ids or [ref.item_id for ref in module.resources if ref.role == "core"]
    lines = []
    for item_id in ids:
        item = items.get(item_id)
        if item is None:
            continue
        minutes = item.signals.get("duration_minutes") if item.kind == "video" else None
        label = f"{item.title} ({minutes} min video)" if minutes else item.title
        lines.append(f"- {label}: {item.url}" if item.url.startswith(("http://", "https://")) else f"- {label}")
    return lines


def plan_calendar(*, plan_id: str, title: str, content: PlanContent, today: date, timezone: str, study_time: time,
                  now: datetime, app_url: str = "", items: Mapping[str, SourceItem] | None = None,
                  sequence: int = 0) -> str:
    """Every session from today on, at the learner's study time, as one VCALENDAR."""
    tz = zone(timezone)
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:{PRODUCT}", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
             f"X-WR-CALNAME:{_text(title)}"]
    for module in content.modules:
        for number, session in enumerate(module.sessions, start=1):
            if session.date < today:
                continue
            start = datetime.combine(session.date, study_time, tzinfo=tz)
            if module.known or session.status in CANCELLED:
                # Sent so a calendar that has this session from an earlier file drops it.
                lines += ["BEGIN:VEVENT", f"UID:{session.id}.{plan_id}@learning-agent", f"DTSTAMP:{_utc(now)}",
                          f"SEQUENCE:{sequence}", f"DTSTART:{_utc(start)}",
                          f"DTEND:{_utc(start + timedelta(minutes=session.minutes))}",
                          f"SUMMARY:{_text(f'Study: {module.title}')}", "STATUS:CANCELLED", "END:VEVENT"]
                continue
            if session.status not in PENDING:
                continue
            note = f"Session {number} of {len(module.sessions)}: {module.goal}\n"
            resources = _resources(module, session, items or {})
            if resources:
                note += "\nWatch or read:\n" + "\n".join(resources) + "\n\n"
            note += "Your check-in for this session comes the next day in the app."
            if app_url:
                note += f"\nOpen your plan: {app_url}"
            lines += [
                "BEGIN:VEVENT",
                f"UID:{session.id}.{plan_id}@learning-agent",
                f"DTSTAMP:{_utc(now)}",
                f"SEQUENCE:{sequence}",
                f"DTSTART:{_utc(start)}",
                f"DTEND:{_utc(start + timedelta(minutes=session.minutes))}",
                f"SUMMARY:{_text(f'Study: {module.title}')}",
                f"DESCRIPTION:{_text(note)}",
                *([f"URL:{app_url}"] if app_url else []),
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                f"DESCRIPTION:{_text(f'Study: {module.title}')}",
                f"TRIGGER:-PT{REMINDER_MINUTES}M",
                "END:VALARM",
                "END:VEVENT",
            ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"
