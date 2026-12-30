# SPDX-FileCopyrightText: 2026 Mario
# SPDX-License-Identifier: GPL-2.0-only OR GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
"""Self-tests for the pure ANCS protocol encoder/decoder (no Bluetooth needed)."""

import struct
import unittest

from ancs_protocol import (
    ActionId,
    AppAttributeId,
    AppDetails,
    CategoryId,
    CommandId,
    EventFlag,
    EventId,
    NotificationAttributeId,
    NotificationDetails,
    build_get_app_attributes,
    build_get_notification_attributes,
    build_perform_action,
    parse_data_source,
    parse_notification_source,
    to_kdeconnect_notification_packet,
)


def _tlv(attr_id: int, value: str) -> bytes:
    raw = value.encode("utf-8")
    return struct.pack("<BH", attr_id, len(raw)) + raw


class TestAncsProtocol(unittest.TestCase):
    def test_parse_notification_added(self) -> None:
        raw = struct.pack(
            "<BBBBI",
            EventId.ADDED,
            EventFlag.POSITIVE_ACTION | EventFlag.NEGATIVE_ACTION,
            CategoryId.SOCIAL,
            1,
            42,
        )
        ev = parse_notification_source(raw)
        self.assertEqual(ev.event_id, EventId.ADDED)
        self.assertEqual(ev.category_id, CategoryId.SOCIAL)
        self.assertEqual(ev.uid, 42)
        self.assertFalse(ev.is_preexisting)
        self.assertTrue(ev.has_positive_action)
        self.assertTrue(ev.has_negative_action)

    def test_roundtrip_data_source_notification_to_kdeconnect(self) -> None:
        ev = parse_notification_source(
            struct.pack(
                "<BBBBI",
                EventId.ADDED,
                EventFlag.NEGATIVE_ACTION,
                CategoryId.EMAIL,
                1,
                99,
            )
        )
        ds_raw = (
            struct.pack("<BI", CommandId.GET_NOTIFICATION_ATTRIBUTES, 99)
            + _tlv(NotificationAttributeId.APP_IDENTIFIER, "com.apple.mobilemail")
            + _tlv(NotificationAttributeId.TITLE, "Hola")
            + _tlv(NotificationAttributeId.SUBTITLE, "Asunto")
            + _tlv(NotificationAttributeId.MESSAGE, "Prueba ANCS")
            + _tlv(NotificationAttributeId.NEGATIVE_ACTION_LABEL, "Borrar")
        )
        details = parse_data_source(ds_raw)
        self.assertIsInstance(details, NotificationDetails)
        packet = to_kdeconnect_notification_packet(
            device_prefix="dev_iphone",
            event=ev,
            details=details,
            app_name="Mail",
        )
        self.assertEqual(packet["type"], "kdeconnect.notification")
        self.assertEqual(packet["body"]["id"], "dev_iphone:99")
        self.assertEqual(packet["body"]["appName"], "Mail")
        self.assertEqual(packet["body"]["title"], "Hola")
        self.assertEqual(packet["body"]["text"], "Asunto\nPrueba ANCS")
        self.assertEqual(packet["body"]["ticker"], "Hola: Asunto\nPrueba ANCS")
        self.assertTrue(packet["body"]["isClearable"])
        self.assertFalse(packet["body"]["silent"])

    def test_parse_app_attributes(self) -> None:
        ds_raw = (
            struct.pack("<B", CommandId.GET_APP_ATTRIBUTES)
            + b"com.apple.mobilemail\x00"
            + _tlv(AppAttributeId.DISPLAY_NAME, "Mail")
        )
        app = parse_data_source(ds_raw)
        self.assertIsInstance(app, AppDetails)
        self.assertEqual(app.app_id, "com.apple.mobilemail")
        self.assertEqual(app.display_name, "Mail")

    def test_removed_notification_maps_to_cancel(self) -> None:
        ev = parse_notification_source(
            struct.pack("<BBBBI", EventId.REMOVED, 0, CategoryId.OTHER, 0, 7)
        )
        pkt = to_kdeconnect_notification_packet(device_prefix="dev_iphone", event=ev)
        self.assertEqual(pkt["body"], {"id": "dev_iphone:7", "isCancel": True})

    def test_builders_produce_valid_command_ids(self) -> None:
        req_notif = build_get_notification_attributes(
            12, include_positive_action=True, include_negative_action=True
        )
        self.assertEqual(req_notif[0], CommandId.GET_NOTIFICATION_ATTRIBUTES)
        req_app = build_get_app_attributes("com.apple.MobileSMS")
        self.assertEqual(req_app[0], CommandId.GET_APP_ATTRIBUTES)
        req_action = build_perform_action(12, ActionId.NEGATIVE)
        self.assertEqual(req_action, struct.pack("<BIB", 2, 12, ActionId.NEGATIVE))


if __name__ == "__main__":
    unittest.main()
