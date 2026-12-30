# kdeconnect-ancs-proto

Minimal proof-of-concept showing that a **non-root Linux user process** can pair with an iPhone over Bluetooth Low Energy (BLE), receive **Apple Notification Center Service (ANCS)** notifications via BlueZ D-Bus (`org.bluez`), and translate them to the `kdeconnect.notification` packet format.

## Files

- `ancs_protocol.py` — Pure, platform-independent ANCS encoder/decoder and `kdeconnect.notification` mapper (based on Apple's public ANCS specification, 2014-10-20 revision).
- `ancs_bluez.py` — Linux BlueZ D-Bus adapter (no root, no system daemon).
  - Normal mode (already paired): keeps a quiet BLE peripheral advertisement (`Discoverable` stays off), subscribes to ANCS GATT characteristics, and prints JSON packets.
  - `--pair` mode: temporarily enables `Discoverable` and registers an `org.bluez.Agent1` that rejects classic audio profile authorizations (A2DP, AVRCP, HFP) so iOS exposes ANCS cleanly over BLE.
- `test_protocol.py` — Unit tests for the pure protocol layer.

## Usage

Run unit tests:
```bash
python3 -m unittest discover -v
```

First-time BLE pairing + live listener (no root):
```bash
python3 -u ancs_bluez.py --pair
```

Subsequent runs (already bonded):
```bash
python3 -u ancs_bluez.py
```

## License

`GPL-2.0-only OR GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL` (SPDX headers included in each file).
