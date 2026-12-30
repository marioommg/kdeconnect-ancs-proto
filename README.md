# kdeconnect-ancs-proto

A minimal proof-of-concept showing that a non-root Linux process can pair with an iPhone over Bluetooth Low Energy (BLE), receive Apple Notification Center Service (ANCS) notifications via BlueZ D-Bus (`org.bluez`), and translate them to `kdeconnect.notification` packets.

## Why I made this

I've been a Windows user since I was 7, and I'm now switching to Fedora. One of the things I used the most on Windows was Phone Link to see my iPhone notifications on my PC. When I tried KDE Connect on iOS, I realized that wasn't working on Linux yet.

Looking at the app's feature list, I saw: *"Notifications sync — Maybe with Apple Notification Center Service (ACNS)"* (with a small typo for *ANCS* — actually fixed in the Italian and Basque translations, which made me smile since Basque hits close to home!). I checked how Windows handles iPhone notifications, and it uses the same Apple protocol (ANCS over BLE).

Then I looked for open-source projects doing this on Linux and found [`ancs4linux`](https://github.com/pzmarzly/ancs4linux) (MIT license, by Paweł Zmarzły). I tried it on Fedora, and voilà — my iPhone notifications popped up on my desktop.

## What I tested and discovered

Testing on Fedora with an iPhone 12, I found a few useful things:

- **No root needed:** a normal user process can register a BLE advertisement, pair, and subscribe to ANCS directly via `org.bluez` on D-Bus (no root daemon or custom D-Bus policies needed).
- **Reject classic audio profiles while pairing:** rejecting `A2DP`, `AVRCP`, and `HFP` during pairing is what makes iOS connect over BLE properly and ask to share notifications.
- **Reconnecting:** after pairing, keeping a quiet peripheral advertisement (with `Discoverable` off) lets the iPhone reconnect over BLE.

## Files

- `ancs_protocol.py`: ANCS encoder/decoder and `kdeconnect.notification` mapper (OS-independent).
- `ancs_bluez.py`: BlueZ D-Bus adapter (includes `--pair` for first-time pairing).
- `test_protocol.py`: basic unit tests for the protocol parser.

## Usage

```bash
python3 -m unittest discover -v      # run tests
python3 -u ancs_bluez.py --pair      # first-time pairing + listener
python3 -u ancs_bluez.py             # subsequent runs
```

## Credits & notes

- Apple's public ANCS specification (2014-10-20 revision).
- [`ancs4linux`](https://github.com/pzmarzly/ancs4linux) (MIT), which I tested first and learned the pairing/audio-rejection idea from.
- I know the `CONTRIBUTING.md` guide is strict about AI use, and I want to be transparent: I used AI assistance to explore the APIs and draft this initial prototype, and I tested and verified everything on my own Fedora + iPhone 12 setup.

## License

`GPL-2.0-only OR GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL` (to match KDE Connect).
