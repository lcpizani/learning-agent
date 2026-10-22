"""The While you were away feed: auto-applied changes, proposals, check-ins, radar and goodbye."""

from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from app.schemas import Notification, NotificationType, Project


def notify(project: Project, type_: NotificationType, text: str, now: datetime) -> Notification:
    notification = Notification(id=f"n-{uuid4().hex[:10]}", type=type_, text=text, created_at=now)
    project.notifications.append(notification)
    return notification


def unread(project: Project) -> list[Notification]:
    return [n for n in project.notifications if not n.read]


def mark_type_read(project: Project, type_: NotificationType) -> int:
    """Close notifications of one type, such as a check-in question that was answered or superseded."""
    count = 0
    for notification in project.notifications:
        if notification.type == type_ and not notification.read:
            notification.read = True
            count += 1
    return count


def recent(project: Project, limit: int = 40) -> list[Notification]:
    return list(reversed(project.notifications[-limit:]))


def mark_read(project: Project, ids: list[str] | None = None) -> int:
    count = 0
    for notification in project.notifications:
        if not notification.read and (ids is None or notification.id in ids):
            notification.read = True
            count += 1
    return count
