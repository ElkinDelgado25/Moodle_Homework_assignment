"""Agenda de próximos eventos, notificaciones y conversaciones del estudiante, con los servicios de Moodle."""

import html
import re
from datetime import datetime

from playwright.sync_api import Page

from .config import Config
from .listing import course_name
from .moodle_api import service_data

MAX_TEXT = 500
TAG = re.compile(r"<[^>]+>")


def plain(value: object, limit: int = MAX_TEXT) -> str:
    text = html.unescape(TAG.sub(" ", str(value or "")))
    return " ".join(text.split())[:limit]


def local_time(timestamp: object) -> str | None:
    if isinstance(timestamp, bool) or not isinstance(timestamp, int) or timestamp <= 0:
        return None
    return datetime.fromtimestamp(timestamp).isoformat()


def events_from_service(events: list) -> list[dict]:
    result = []
    for event in events:
        if not isinstance(event, dict):
            continue
        start = event.get("timestart")
        duration = event.get("timeduration") if isinstance(event.get("timeduration"), int) else 0
        item = {"name": plain(event.get("name"), 200), "type": str(event.get("modulename") or event.get("eventtype") or ""),
                "action": plain(event.get("activitystr"), 200), "starts_at": local_time(start),
                "ends_at": local_time(start + duration) if duration and isinstance(start, int) else None,
                "course": course_name((event.get("course") or {}).get("fullname")) if isinstance(event.get("course"), dict) else "",
                "url": str(event.get("url") or ""), "description": plain(event.get("description")),
                "location": plain(event.get("location"), 200)}
        result.append({key: value for key, value in item.items() if value not in (None, "")})
    return result


def notifications_from_service(items: list) -> list[dict]:
    result = []
    for item in items:
        if isinstance(item, dict):
            result.append({"subject": plain(item.get("subject"), 200), "text": plain(item.get("text") or item.get("fullmessage")),
                           "created_at": local_time(item.get("timecreated")), "read": bool(item.get("read")),
                           "url": str(item.get("contexturl") or "")})
    return result


def conversations_from_service(items: list, user_id: int) -> list[dict]:
    result = []
    for item in items:
        if not isinstance(item, dict):
            continue
        others = [str(member.get("fullname") or "") for member in item.get("members") or []
                  if isinstance(member, dict) and member.get("id") != user_id]
        messages = [message for message in item.get("messages") or [] if isinstance(message, dict)]
        last = messages[0] if messages else {}
        result.append({"with": plain(item.get("name"), 200) or ", ".join(name for name in others if name) or "Notas personales",
                       "unread": int(item.get("unreadcount") or 0), "last_message": plain(last.get("text")),
                       "sent_at": local_time(last.get("timecreated"))})
    return result


def upcoming_events(page: Page, config: Config, course_id: str | None) -> list[dict]:
    """Próximos eventos de todas las materias (course_id=None) o de una: tareas, cuestionarios, foros, clases."""
    data = service_data(page, config, "core_calendar_get_calendar_upcoming_view",
                        {"courseid": int(course_id) if course_id else 1, "categoryid": 0})
    events = data.get("events") if isinstance(data, dict) else None
    return events_from_service(events if isinstance(events, list) else [])


def inbox(page: Page, config: Config, user_id: int, limit: int) -> dict:
    notices = service_data(page, config, "message_popup_get_popup_notifications",
                           {"useridto": user_id, "limit": limit, "offset": 0, "newestfirst": True})
    chats = service_data(page, config, "core_message_get_conversations", {"userid": user_id, "limitnum": limit})
    notifications = notices.get("notifications") if isinstance(notices, dict) else None
    conversations = chats.get("conversations") if isinstance(chats, dict) else None
    return {"notifications": notifications_from_service(notifications if isinstance(notifications, list) else []),
            "unread_notifications": int(notices.get("unreadcount") or 0) if isinstance(notices, dict) else 0,
            "conversations": conversations_from_service(conversations if isinstance(conversations, list) else [], user_id)}
