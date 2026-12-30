# SPDX-FileCopyrightText: 2026 Mario
# SPDX-License-Identifier: GPL-2.0-only OR GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
"""Pure Apple Notification Center Service (ANCS) protocol encoder/decoder.

This module has zero OS or Bluetooth-stack dependencies so it can be reused
or ported to other platforms (e.g. C++/Qt in kdeconnect-kde) without change.
Based on Apple's public ANCS specification (2014-10-20 revision).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from enum import IntEnum, IntFlag
from typing import Any

# Public UUIDs defined by Apple's ANCS specification
ANCS_SERVICE_UUID = "7905f431-b5ce-4e99-a40f-4b1e122d00d0"
NOTIFICATION_SOURCE_UUID = "9fbf120d-6301-42d9-8c58-25e699a21dbd"
CONTROL_POINT_UUID = "69d1d8f3-45e1-49a8-9821-9bbdfdaad9d9"
DATA_SOURCE_UUID = "22eac6e9-24d6-4bb5-be44-b36ace7c7bfb"

MAX_ATTR_LENGTH = 0xFFFF


class EventId(IntEnum):
    ADDED = 0
    MODIFIED = 1
    REMOVED = 2


class EventFlag(IntFlag):
    SILENT = 1 << 0
    IMPORTANT = 1 << 1
    PRE_EXISTING = 1 << 2
    POSITIVE_ACTION = 1 << 3
    NEGATIVE_ACTION = 1 << 4


class CategoryId(IntEnum):
    OTHER = 0
    INCOMING_CALL = 1
    MISSED_CALL = 2
    VOICEMAIL = 3
    SOCIAL = 4
    SCHEDULE = 5
    EMAIL = 6
    NEWS = 7
    HEALTH_AND_FITNESS = 8
    BUSINESS_AND_FINANCE = 9
    LOCATION = 10
    ENTERTAINMENT = 11


class CommandId(IntEnum):
    GET_NOTIFICATION_ATTRIBUTES = 0
    GET_APP_ATTRIBUTES = 1
    PERFORM_NOTIFICATION_ACTION = 2


class NotificationAttributeId(IntEnum):
    APP_IDENTIFIER = 0
    TITLE = 1
    SUBTITLE = 2
    MESSAGE = 3
    MESSAGE_SIZE = 4
    DATE = 5
    POSITIVE_ACTION_LABEL = 6
    NEGATIVE_ACTION_LABEL = 7


class AppAttributeId(IntEnum):
    DISPLAY_NAME = 0


class ActionId(IntEnum):
    POSITIVE = 0
    NEGATIVE = 1


@dataclass(frozen=True)
class NotificationEvent:
    """Decoded 8-byte packet received from the ANCS Notification Source."""

    event_id: EventId
    flags: EventFlag
    category_id: CategoryId
    category_count: int
    uid: int

    @property
    def is_preexisting(self) -> bool:
        return bool(self.flags & EventFlag.PRE_EXISTING)

    @property
    def is_silent(self) -> bool:
        return bool(self.flags & EventFlag.SILENT)

    @property
    def has_positive_action(self) -> bool:
        return bool(self.flags & EventFlag.POSITIVE_ACTION)

    @property
    def has_negative_action(self) -> bool:
        return bool(self.flags & EventFlag.NEGATIVE_ACTION)


@dataclass(frozen=True)
class NotificationDetails:
    """Decoded response for GetNotificationAttributes from Data Source."""

    uid: int
    app_id: str = ""
    title: str = ""
    subtitle: str = ""
    message: str = ""
    positive_action_label: str | None = None
    negative_action_label: str | None = None


@dataclass(frozen=True)
class AppDetails:
    """Decoded response for GetAppAttributes from Data Source."""

    app_id: str
    display_name: str


def parse_notification_source(raw: bytes) -> NotificationEvent:
    """Parse an 8-byte Notification Source GATT notification."""
    if len(raw) != 8:
        raise ValueError(f"Expected 8 bytes for Notification Source, got {len(raw)}")
    event_id, flags, category_id, category_count, uid = struct.unpack("<BBBBI", raw)
    return NotificationEvent(
        event_id=EventId(event_id),
        flags=EventFlag(flags),
        category_id=CategoryId(category_id),
        category_count=category_count,
        uid=uid,
    )


def build_get_notification_attributes(
    uid: int,
    *,
    include_positive_action: bool = False,
    include_negative_action: bool = False,
    max_title_len: int = MAX_ATTR_LENGTH,
    max_subtitle_len: int = MAX_ATTR_LENGTH,
    max_message_len: int = MAX_ATTR_LENGTH,
) -> bytes:
    """Build a Control Point request for a notification's text attributes."""
    payload = bytearray(
        struct.pack(
            "<BIBBHBHBH",
            CommandId.GET_NOTIFICATION_ATTRIBUTES,
            uid,
            NotificationAttributeId.APP_IDENTIFIER,
            NotificationAttributeId.TITLE,
            max_title_len,
            NotificationAttributeId.SUBTITLE,
            max_subtitle_len,
            NotificationAttributeId.MESSAGE,
            max_message_len,
        )
    )
    if include_positive_action:
        payload.append(NotificationAttributeId.POSITIVE_ACTION_LABEL)
    if include_negative_action:
        payload.append(NotificationAttributeId.NEGATIVE_ACTION_LABEL)
    return bytes(payload)


def build_get_app_attributes(app_id: str) -> bytes:
    """Build a Control Point request for an app's localized display name."""
    encoded_id = app_id.encode("utf-8") + b"\x00"
    return struct.pack("<B", CommandId.GET_APP_ATTRIBUTES) + encoded_id + struct.pack(
        "<B", AppAttributeId.DISPLAY_NAME
    )


def build_perform_action(uid: int, action: ActionId) -> bytes:
    """Build a Control Point command to trigger a positive or negative action."""
    return struct.pack("<BIB", CommandId.PERFORM_NOTIFICATION_ACTION, uid, action)


def _read_tlv_attributes(data: bytes) -> dict[int, str]:
    """Read (uint8 id, uint16 length, utf8 bytes) tuples from a Data Source buffer."""
    attrs: dict[int, str] = {}
    offset = 0
    while offset + 3 <= len(data):
        attr_id, length = struct.unpack_from("<BH", data, offset)
        offset += 3
        if offset + length > len(data):
            raise ValueError(
                f"Truncated ANCS attribute {attr_id}: need {length} bytes, "
                f"have {len(data) - offset}"
            )
        attrs[attr_id] = data[offset : offset + length].decode("utf-8", errors="replace")
        offset += length
    return attrs


def parse_data_source(raw: bytes) -> NotificationDetails | AppDetails:
    """Parse a Data Source response packet into typed notification or app details."""
    if not raw:
        raise ValueError("Empty ANCS Data Source packet")
    command_id = CommandId(raw[0])
    body = raw[1:]

    if command_id == CommandId.GET_NOTIFICATION_ATTRIBUTES:
        if len(body) < 4:
            raise ValueError("Truncated NotificationUID in Data Source response")
        (uid,) = struct.unpack_from("<I", body, 0)
        attrs = _read_tlv_attributes(body[4:])
        return NotificationDetails(
            uid=uid,
            app_id=attrs.get(NotificationAttributeId.APP_IDENTIFIER, ""),
            title=attrs.get(NotificationAttributeId.TITLE, ""),
            subtitle=attrs.get(NotificationAttributeId.SUBTITLE, ""),
            message=attrs.get(NotificationAttributeId.MESSAGE, ""),
            positive_action_label=attrs.get(NotificationAttributeId.POSITIVE_ACTION_LABEL),
            negative_action_label=attrs.get(NotificationAttributeId.NEGATIVE_ACTION_LABEL),
        )

    if command_id == CommandId.GET_APP_ATTRIBUTES:
        sep = body.find(b"\x00")
        if sep == -1:
            raise ValueError("Missing NUL terminator in GetAppAttributes response")
        app_id = body[:sep].decode("utf-8", errors="replace")
        attrs = _read_tlv_attributes(body[sep + 1 :])
        return AppDetails(
            app_id=app_id,
            display_name=attrs.get(AppAttributeId.DISPLAY_NAME, app_id),
        )

    raise ValueError(f"Unexpected CommandID in Data Source: {command_id}")


def to_kdeconnect_notification_packet(
    *,
    device_prefix: str,
    event: NotificationEvent,
    details: NotificationDetails | None = None,
    app_name: str | None = None,
) -> dict[str, Any]:
    """Map an ANCS event/details pair to a `kdeconnect.notification` packet dict."""
    notif_id = f"{device_prefix}:{event.uid}"

    if event.event_id == EventId.REMOVED:
        return {
            "type": "kdeconnect.notification",
            "body": {
                "id": notif_id,
                "isCancel": True,
            },
        }

    title = details.title if details else ""
    subtitle = details.subtitle if details else ""
    message = details.message if details else ""
    if subtitle and message:
        text = f"{subtitle}\n{message}"
    else:
        text = subtitle or message
    ticker = f"{title}: {text}" if (title and text) else (title or text)

    body: dict[str, Any] = {
        "id": notif_id,
        "appName": app_name or (details.app_id if details else ""),
        "title": title,
        "text": text,
        "ticker": ticker,
        "isClearable": event.has_negative_action,
        "silent": event.is_silent,
    }
    return {
        "type": "kdeconnect.notification",
        "body": body,
    }
