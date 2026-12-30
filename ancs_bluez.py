# SPDX-FileCopyrightText: 2026 Mario
# SPDX-License-Identifier: GPL-2.0-only OR GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
"""Self-contained Linux BlueZ D-Bus prototype for ANCS (no root required).

Combines three minimal pieces into a single runnable script:
1. Registers a quiet BLE peripheral advertisement (Discoverable stays off) so
   a bonded iPhone keeps/re-establishes its LE connection.
2. Automatically discovers and subscribes (`StartNotify`) to the ANCS GATT
   characteristics whenever they appear in BlueZ.
3. Decodes ANCS packets via `ancs_protocol` and prints `kdeconnect.notification`
   JSON packets live to stdout.
"""

import json
import sys
from typing import Any

from dasbus.connection import SystemMessageBus
from dasbus.error import DBusError
from dasbus.loop import EventLoop
from dasbus.server.interface import dbus_interface
from dasbus.typing import Bool, List, ObjPath, Str, UInt32

from ancs_protocol import (
    ANCS_SERVICE_UUID,
    CONTROL_POINT_UUID,
    DATA_SOURCE_UUID,
    NOTIFICATION_SOURCE_UUID,
    AppDetails,
    EventId,
    NotificationDetails,
    NotificationEvent,
    build_get_app_attributes,
    build_get_notification_attributes,
    parse_data_source,
    parse_notification_source,
    to_kdeconnect_notification_packet,
)

BLUEZ_SERVICE = "org.bluez"
OBJECT_MANAGER_IFACE = "org.freedesktop.DBus.ObjectManager"
ADAPTER_IFACE = "org.bluez.Adapter1"
AD_MANAGER_IFACE = "org.bluez.LEAdvertisingManager1"
AGENT_MANAGER_IFACE = "org.bluez.AgentManager1"
GATT_SERVICE_IFACE = "org.bluez.GattService1"
GATT_CHAR_IFACE = "org.bluez.GattCharacteristic1"
AD_PATH = "/org/kdeconnect/ancs_proto/reconnect_ad"
AGENT_PATH = "/org/kdeconnect/ancs_proto/agent"

REJECTED_SERVICE_PREFIXES = (
    "0000110a",  # Audio Source (A2DP)
    "0000110b",  # Audio Sink (A2DP)
    "0000110c",  # AVRCP Target
    "0000110d",  # A2DP
    "0000110e",  # AVRCP
    "00001112",  # Headset Audio Gateway
    "0000111e",  # Handsfree (HFP)
    "0000111f",  # Handsfree Audio Gateway
)


@dbus_interface("org.bluez.LEAdvertisement1")
class ReconnectAdvertisement:
    """BLE peripheral advertisement soliciting ANCS."""

    def __init__(self, local_name: str | None = None):
        self._local_name = local_name

    @property
    def Type(self) -> Str:
        return "peripheral"

    @property
    def SolicitUUIDs(self) -> List[Str]:
        return [ANCS_SERVICE_UUID]

    @property
    def IncludeTxPower(self) -> Bool:
        return True

    def Release(self) -> None:
        print("[ANCS] Advertisement released by BlueZ.", flush=True)


@dbus_interface("org.bluez.Agent1")
class AncsPairingAgent:
    """Rejects classic audio authorizations during on-demand ANCS pairing."""

    def Release(self) -> None:
        print("[PAIR] Agent released by BlueZ.", flush=True)

    def RequestPinCode(self, device: ObjPath) -> Str:
        raise DBusError("org.bluez.Error.Rejected", "PIN entry not supported")

    def DisplayPinCode(self, device: ObjPath, pincode: Str) -> None:
        print(f"[PAIR] PIN for {device}: {pincode}", flush=True)

    def RequestPasskey(self, device: ObjPath) -> UInt32:
        raise DBusError("org.bluez.Error.Rejected", "Passkey entry not supported")

    def DisplayPasskey(self, device: ObjPath, passkey: UInt32, entered: UInt32) -> None:
        print(f"[PAIR] Passkey for {device}: {passkey:06d}", flush=True)

    def RequestConfirmation(self, device: ObjPath, passkey: UInt32) -> None:
        print(f"[PAIR] Confirming pairing for {device} (passkey {passkey:06d})", flush=True)

    def RequestAuthorization(self, device: ObjPath) -> None:
        print(f"[PAIR] Authorizing BLE pairing for {device}", flush=True)

    def AuthorizeService(self, device: ObjPath, uuid: Str) -> None:
        if uuid.lower().startswith(REJECTED_SERVICE_PREFIXES):
            print(f"[PAIR] Rejecting classic audio profile {uuid[:8]} (expected)", flush=True)
            raise DBusError("org.bluez.Error.Rejected", "Classic audio profile rejected for ANCS")
        print(f"[PAIR] Allowing service {uuid[:8]}", flush=True)

    def Cancel(self) -> None:
        print("[PAIR] Cancelled.", flush=True)


def find_adapter_path(bus: SystemMessageBus) -> str | None:
    objects: dict[str, dict[str, dict[str, Any]]] = bus.get_proxy(
        BLUEZ_SERVICE, "/"
    ).GetManagedObjects()
    for path, ifaces in sorted(objects.items()):
        if AD_MANAGER_IFACE in ifaces:
            return path
    return None


def find_ancs_characteristics(bus: SystemMessageBus) -> tuple[str, dict[str, str]] | None:
    objects: dict[str, dict[str, dict[str, Any]]] = bus.get_proxy(
        BLUEZ_SERVICE, "/"
    ).GetManagedObjects()

    ancs_services: dict[str, str] = {}
    for path, ifaces in objects.items():
        svc = ifaces.get(GATT_SERVICE_IFACE)
        if svc and svc["UUID"].unpack().lower() == ANCS_SERVICE_UUID:
            ancs_services[path] = svc["Device"].unpack()

    if not ancs_services:
        return None

    chars_by_device: dict[str, dict[str, str]] = {}
    for path, ifaces in objects.items():
        ch = ifaces.get(GATT_CHAR_IFACE)
        if not ch:
            continue
        svc_path = ch["Service"].unpack()
        if svc_path not in ancs_services:
            continue
        device_path = ancs_services[svc_path]
        chars_by_device.setdefault(device_path, {})[ch["UUID"].unpack().lower()] = path

    needed = {NOTIFICATION_SOURCE_UUID, CONTROL_POINT_UUID, DATA_SOURCE_UUID}
    for device_path, char_map in chars_by_device.items():
        if needed.issubset(char_map):
            return device_path, char_map
    return None


class AncsLiveClient:
    """Watches BlueZ for ANCS characteristics and prints KDE Connect packets."""

    def __init__(self, bus: SystemMessageBus, on_subscribed: Any = None):
        self.bus = bus
        self.on_subscribed = on_subscribed
        self.manager = bus.get_proxy(BLUEZ_SERVICE, "/", OBJECT_MANAGER_IFACE)
        self.active_device: str | None = None
        self.ns_proxy: Any = None
        self.cp_proxy: Any = None
        self.ds_proxy: Any = None

        self._events: dict[int, NotificationEvent] = {}
        self._app_names: dict[str, str] = {}
        self._pending_for_app: dict[str, list[tuple[NotificationEvent, NotificationDetails]]] = {}

    def start(self) -> None:
        self.manager.InterfacesAdded.connect(self._on_interfaces_added)
        self.manager.InterfacesRemoved.connect(self._on_interfaces_removed)
        self._try_attach()

    def _on_interfaces_added(self, _path: str, _ifaces: dict[str, Any]) -> None:
        if self.active_device is None:
            self._try_attach()

    def _on_interfaces_removed(self, path: str, ifaces: list[str]) -> None:
        if self.active_device and path.startswith(self.active_device) and (
            GATT_CHAR_IFACE in ifaces or GATT_SERVICE_IFACE in ifaces
        ):
            print(f"[ANCS] Device disconnected ({self.active_device}). Waiting to reconnect...", flush=True)
            self._detach()

    def _detach(self) -> None:
        for proxy in (self.ns_proxy, self.ds_proxy):
            if proxy is not None:
                try:
                    proxy.PropertiesChanged.disconnect()
                except Exception:
                    pass
        self.ns_proxy = self.cp_proxy = self.ds_proxy = None
        self.active_device = None
        self._events.clear()
        self._pending_for_app.clear()

    def _try_attach(self) -> None:
        found = find_ancs_characteristics(self.bus)
        if not found:
            return
        device_path, char_map = found
        self.ns_proxy = self.bus.get_proxy(BLUEZ_SERVICE, char_map[NOTIFICATION_SOURCE_UUID])
        self.cp_proxy = self.bus.get_proxy(BLUEZ_SERVICE, char_map[CONTROL_POINT_UUID])
        self.ds_proxy = self.bus.get_proxy(BLUEZ_SERVICE, char_map[DATA_SOURCE_UUID])
        self.active_device = device_path

        try:
            self.ds_proxy.PropertiesChanged.connect(self._on_data_source)
            self.ns_proxy.PropertiesChanged.connect(self._on_notification_source)
            self.ds_proxy.StartNotify()
            self.ns_proxy.StartNotify()
        except Exception as exc:
            print(f"[ANCS] Failed to subscribe on {device_path}: {exc}", flush=True)
            self._detach()
            return

        print(f"[ANCS] Subscribed on {device_path}! Waiting for notifications...", flush=True)
        if self.on_subscribed is not None:
            self.on_subscribed()

    def _emit(self, packet: dict[str, Any]) -> None:
        print(json.dumps(packet, ensure_ascii=False, indent=2), flush=True)

    def _on_notification_source(
        self, interface: str, changed: dict[str, Any], _invalidated: list[str]
    ) -> None:
        if interface != GATT_CHAR_IFACE or "Value" not in changed:
            return
        event = parse_notification_source(bytes(changed["Value"].unpack()))

        if event.event_id == EventId.REMOVED:
            self._events.pop(event.uid, None)
            self._emit(
                to_kdeconnect_notification_packet(
                    device_prefix=(self.active_device or "ios").rsplit("/", 1)[-1],
                    event=event,
                )
            )
            return

        if event.event_id == EventId.ADDED and event.is_preexisting:
            return

        self._events[event.uid] = event
        req = build_get_notification_attributes(
            event.uid,
            include_positive_action=event.has_positive_action,
            include_negative_action=event.has_negative_action,
        )
        self.cp_proxy.WriteValue(list(req), {})

    def _on_data_source(
        self, interface: str, changed: dict[str, Any], _invalidated: list[str]
    ) -> None:
        if interface != GATT_CHAR_IFACE or "Value" not in changed:
            return
        parsed = parse_data_source(bytes(changed["Value"].unpack()))
        prefix = (self.active_device or "ios").rsplit("/", 1)[-1]

        if isinstance(parsed, NotificationDetails):
            event = self._events.get(parsed.uid)
            if not event:
                return
            app_name = self._app_names.get(parsed.app_id)
            if app_name is not None:
                self._emit(
                    to_kdeconnect_notification_packet(
                        device_prefix=prefix,
                        event=event,
                        details=parsed,
                        app_name=app_name,
                    )
                )
            else:
                first_request = parsed.app_id not in self._pending_for_app
                self._pending_for_app.setdefault(parsed.app_id, []).append((event, parsed))
                if first_request:
                    self.cp_proxy.WriteValue(list(build_get_app_attributes(parsed.app_id)), {})

        elif isinstance(parsed, AppDetails):
            self._app_names[parsed.app_id] = parsed.display_name
            for event, details in self._pending_for_app.pop(parsed.app_id, []):
                self._emit(
                    to_kdeconnect_notification_packet(
                        device_prefix=prefix,
                        event=event,
                        details=details,
                        app_name=parsed.display_name,
                    )
                )


def main() -> int:
    pair_mode = "--pair" in sys.argv[1:]
    bus = SystemMessageBus()
    adapter_path = find_adapter_path(bus)
    if not adapter_path:
        print("No BlueZ BLE adapter found.", file=sys.stderr)
        return 1

    adapter = bus.get_proxy(BLUEZ_SERVICE, adapter_path, ADAPTER_IFACE)
    ad_manager = bus.get_proxy(BLUEZ_SERVICE, adapter_path, AD_MANAGER_IFACE)
    agent_manager = bus.get_proxy(BLUEZ_SERVICE, "/org/bluez", AGENT_MANAGER_IFACE)

    ad = ReconnectAdvertisement()
    bus.publish_object(AD_PATH, ad)
    ad_manager.RegisterAdvertisement(AD_PATH, {})

    agent_registered = False
    if pair_mode:
        bus.publish_object(AGENT_PATH, AncsPairingAgent())
        agent_manager.RegisterAgent(AGENT_PATH, "DisplayYesNo")
        agent_manager.RequestDefaultAgent(AGENT_PATH)
        agent_registered = True
        adapter.Discoverable = True
        print(
            f"[PAIR] Ready on {adapter_path} (NO root). "
            "Pair with 'fedora' on your iPhone (forget any previous entry first).",
            flush=True,
        )
    else:
        print(
            f"[ANCS] Quiet BLE advertisement active on {adapter_path} (NO root, Discoverable off).",
            flush=True,
        )

    def stop_discoverable() -> None:
        if pair_mode:
            try:
                adapter.Discoverable = False
                print("[PAIR] Paired! Discoverable turned back off.", flush=True)
            except Exception:
                pass

    client = AncsLiveClient(bus, on_subscribed=stop_discoverable)
    client.start()

    try:
        EventLoop().run()
    except KeyboardInterrupt:
        print("\n[ANCS] Stopping...")
    finally:
        try:
            ad_manager.UnregisterAdvertisement(AD_PATH)
        except Exception:
            pass
        if agent_registered:
            try:
                agent_manager.UnregisterAgent(AGENT_PATH)
            except Exception:
                pass
        if pair_mode:
            try:
                adapter.Discoverable = False
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
