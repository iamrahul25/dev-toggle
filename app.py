"""DevToggle for Windows: set up a phone once over USB, then use adb over Wi-Fi.

Run it with:  python app.py
It needs only Python 3.10+ and adb (Android SDK Platform-Tools). There is nothing to pip install.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import string
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent
UI = HERE / "ui.html"
APK = HERE / "DevToggle.apk"
KNOWN_FILE = HERE / "phones.json"
SCREENSHOTS = HERE / "screenshots"

PACKAGE = "com.rahul.devtoggle"
PERMISSION = "android.permission.WRITE_SECURE_SETTINGS"

PAIRING = "_adb-tls-pairing._tcp"
CONNECT = "_adb-tls-connect._tcp"

# Where phone makers keep the name people know the phone by.
MARKET_NAMES = (
    "ro.vivo.product.release.name",
    "ro.vivo.market.name",
    "ro.product.marketname",
    "ro.vendor.oplus.market.name",
    "ro.config.marketing_name",
)


# --------------------------------------------------------------------------- adb


class AdbError(Exception):
    """An adb command failed. The message is meant for the user."""


@dataclass(frozen=True)
class Device:
    serial: str  # What adb calls it: a USB serial, an ip:port or an mDNS name.
    state: str  # "device" when usable, else "offline", "unauthorized"...
    model: str

    @property
    def wireless(self) -> bool:
        return CONNECT in self.serial or re.search(r":\d+$", self.serial) is not None


@dataclass(frozen=True)
class Service:
    name: str
    kind: str
    address: str


def parse_devices(text: str) -> list[Device]:
    devices = []
    for line in text.splitlines():
        # mDNS names can contain spaces, e.g. "adb-SERIAL-abc123 (2)._adb-tls-connect._tcp".
        match = re.match(
            r"(\S.*?)\s+(device|offline|unauthorized|authorizing|connecting|recovery|sideload"
            r"|no permissions)\b(.*)$",
            line,
        )
        if match and not line.startswith(("List of", "*")):
            model = re.search(r"\bmodel:(\S+)", match[3])
            name = model[1].replace("_", " ") if model else ""
            devices.append(Device(match[1], match[2], name))
    return devices


def parse_services(text: str) -> list[Service]:
    services = []
    for line in text.splitlines():
        match = re.match(r"(\S.*?)\s+(_adb[\w-]*\._tcp)\.?\s+(\S+:\d+)", line)
        if match:
            services.append(Service(match[1], match[2], match[3]))
    return services


def serial_from_name(name: str) -> str | None:
    """adb-SERIAL-abc123 -> SERIAL. Phones announce themselves under this name."""
    match = re.match(r"adb-(.+)-[A-Za-z0-9]{6}(?=$|[ .])", name)
    return match[1] if match else None


def find_adb() -> str | None:
    if on_path := shutil.which("adb"):
        return on_path
    roots = [os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT")]
    if local := os.environ.get("LOCALAPPDATA"):
        roots.append(str(Path(local, "Android", "Sdk")))
    for root in filter(None, roots):
        candidate = Path(root, "platform-tools", "adb.exe")
        if candidate.exists():
            return str(candidate)
    return None


class Adb:
    def __init__(self, path: str):
        self.path = path
        self._serials: dict[str, str] = {}

    def raw(self, *args: str, timeout: float = 20) -> subprocess.CompletedProcess[bytes]:
        try:
            return subprocess.run(
                [self.path, *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            raise AdbError(f"adb {args[0]} took longer than {timeout:.0f} seconds.") from None

    def run(self, *args: str, timeout: float = 20) -> str:
        done = self.raw(*args, timeout=timeout)
        text = (done.stdout + b"\n" + done.stderr).decode("utf-8", "replace").strip()
        if done.returncode != 0:
            raise AdbError(text or f"adb {args[0]} failed.")
        return text

    def devices(self) -> list[Device]:
        return parse_devices(self.run("devices", "-l"))

    def services(self) -> list[Service]:
        return parse_services(self.run("mdns", "services"))

    def hardware_serial(self, device: Device) -> str:
        """The phone's own serial, so one phone is recognised over USB and Wi-Fi alike."""
        if not device.wireless:
            return device.serial
        if serial := serial_from_name(device.serial):
            return serial
        if device.serial not in self._serials and device.state == "device":
            self._serials[device.serial] = self.run(
                "-s", device.serial, "shell", "getprop", "ro.serialno", timeout=8
            )
        return self._serials.get(device.serial, device.serial)

    def phone_name(self, device: Device) -> str:
        """The name on the box, e.g. "iQOO Neo 7", when the maker stores one."""
        script = "; ".join(f"getprop {name}" for name in MARKET_NAMES)
        try:
            text = self.run("-s", device.serial, "shell", script, timeout=8)
        except AdbError:
            text = ""
        return next((line.strip() for line in text.splitlines() if line.strip()), device.model)

    def pair(self, address: str, code: str) -> str | None:
        """Pairs and returns the phone's mDNS name when adb reports it."""
        text = self.run("pair", address, code, timeout=30)
        if "Successfully paired" not in text:
            raise AdbError(text)
        guid = re.search(r"guid=([^\]]+)", text)
        return guid[1] if guid else None

    def connect(self, target: str) -> None:
        # adb exits with 0 even when connecting fails, so the text decides.
        text = self.run("connect", target, timeout=20)
        if not re.search(r"^(already )?connected to", text, re.MULTILINE):
            raise AdbError(text)

    def connect_service(self, service: Service) -> None:
        """Prefers the name: it stays the same when the phone picks a new port."""
        try:
            self.connect(f"{service.name}.{service.kind}")
        except AdbError:
            self.connect(service.address)

    def disconnect(self, serial: str) -> None:
        self.run("disconnect", serial)

    def turn_off(self, serial: str) -> None:
        """Turns off everything the phone app turns on. The link in use goes last, as it cuts us off."""
        links = ["adb_wifi_enabled", "adb_enabled"]
        if CONNECT in serial or ":" in serial:
            links.reverse()
        # Ask DevToggle first, as some makers (vivo, for one) silently ignore "settings put" from
        # adb. The rest covers phones that were only paired and don't have the app.
        commands = [f"am broadcast -n {PACKAGE}/.TurnOffReceiver"]
        for key in ("development_settings_enabled", *links):
            commands.append(f"settings put global {key} 0")
        # No check of the result: the connection drops before adb can report one.
        self.raw("-s", serial, "shell", "; ".join(commands))

    def install(self, serial: str, apk: Path) -> None:
        self.run("-s", serial, "install", "-r", str(apk), timeout=300)

    def grant(self, serial: str) -> None:
        self.run("-s", serial, "shell", "pm", "grant", PACKAGE, PERMISSION)
        dump = self.run("-s", serial, "shell", "dumpsys", "package", PACKAGE)
        if f"{PERMISSION}: granted=true" not in dump:
            raise AdbError("The phone accepted the command but did not grant the permission.")

    def open_app(self, serial: str) -> None:
        self.run("-s", serial, "shell", "am", "start", "-n", f"{PACKAGE}/.MainActivity")

    def screenshot(self, serial: str) -> bytes:
        done = self.raw("-s", serial, "exec-out", "screencap", "-p", timeout=30)
        # Phones with two screens print a warning before the picture.
        start = done.stdout.find(b"\x89PNG")
        if start < 0:
            raise AdbError("The phone did not return a picture. Is the screen unlocked?")
        return done.stdout[start:]


def explain(error: Exception) -> str:
    """Turns the adb errors people actually meet into something they can act on."""
    text = str(error)
    if "INSTALL_FAILED_UPDATE_INCOMPATIBLE" in text:
        return "The phone has this app signed with a different key. Uninstall it there and try again."
    if "INSTALL_FAILED_USER_RESTRICTED" in text or "INSTALL_FAILED_ABORTED" in text:
        return (
            "The phone blocked the install. Unlock it and accept the prompt, or turn on "
            '"Install via USB" in Developer options.'
        )
    if "SecurityException" in text and "grant" in text.lower():
        return (
            "The phone blocked the permission. In Developer options turn on "
            '"USB debugging (Security settings)" or "Disable permission monitoring", then try again.'
        )
    if "INSTALL_FAILED_VERSION_DOWNGRADE" in text:
        return "The phone has a newer version of this app. Uninstall it there and try again."
    if "INSTALL_PARSE_FAILED_NOT_APK" in text:
        return "That file isn't a working APK."
    if failure := re.search(r"Failure \[(\w+)", text):
        return f"The phone refused the install ({failure[1]})."
    return text


# ------------------------------------------------------------------------ QR code


def qr_matrix(text: str) -> list[list[bool]]:
    """Encodes up to 78 bytes as a version 4-L QR code (33 x 33), which fits a pairing code."""
    size, data_len, ecc_len = 33, 80, 20
    data = text.encode("utf-8")
    if len(data) > data_len - 2:
        raise ValueError("Too long for this QR code")

    # Byte mode, length, data, terminator, then padding.
    bits = "0100" + f"{len(data):08b}" + "".join(f"{b:08b}" for b in data) + "0000"
    words = [int(bits[i : i + 8], 2) for i in range(0, len(bits), 8)]
    pads = (0xEC, 0x11)
    words += [pads[i % 2] for i in range(data_len - len(words))]

    # Reed-Solomon error correction over GF(256).
    def mul(a: int, b: int) -> int:
        out = 0
        while b:
            if b & 1:
                out ^= a
            a = (a << 1) ^ (0x11D if a & 0x80 else 0)
            b >>= 1
        return out

    generator, root = [1], 1
    for _ in range(ecc_len):
        shifted = generator + [0]
        for i, coefficient in enumerate(generator):
            shifted[i + 1] ^= mul(coefficient, root)
        generator, root = shifted, mul(root, 2)
    remainder = [0] * ecc_len
    for word in words:
        factor = word ^ remainder[0]
        remainder = remainder[1:] + [0]
        for i in range(ecc_len):
            remainder[i] ^= mul(generator[i + 1], factor)
    stream = "".join(f"{w:08b}" for w in words + remainder)

    grid: list[list[bool | None]] = [[None] * size for _ in range(size)]

    def square(row: int, col: int, radius: int, light_ring: int) -> None:
        for r in range(max(0, row - radius), min(size, row + radius + 1)):
            for c in range(max(0, col - radius), min(size, col + radius + 1)):
                ring = max(abs(r - row), abs(c - col))
                grid[r][c] = ring != light_ring and ring != 4

    for i in range(size):  # Timing lines
        grid[6][i] = grid[i][6] = i % 2 == 0
    for row, col in ((3, 3), (3, size - 4), (size - 4, 3)):  # Finders
        square(row, col, 4, 2)
    square(26, 26, 2, 1)  # Alignment

    # Format: level L with mask 0.
    format_data = 0b01 << 3
    rest = format_data
    for _ in range(10):
        rest = (rest << 1) ^ ((rest >> 9) * 0x537)
    format_bits = (format_data << 10 | rest) ^ 0x5412
    first = [(i, 8) for i in range(6)] + [(7, 8), (8, 8), (8, 7)] + [(8, 14 - i) for i in range(9, 15)]
    second = [(8, size - 1 - i) for i in range(8)] + [(size - 15 + i, 8) for i in range(8, 15)]
    for places in (first, second):
        for i, (row, col) in enumerate(places):
            grid[row][col] = bool(format_bits >> i & 1)
    grid[size - 8][8] = True

    # Data goes up and down in two-column strips from the right, skipping the timing column.
    position, upward = 0, True
    for right in (*range(size - 1, 6, -2), 5, 3, 1):
        for row in range(size - 1, -1, -1) if upward else range(size):
            for col in (right, right - 1):
                if grid[row][col] is None:
                    bit = position < len(stream) and stream[position] == "1"
                    grid[row][col] = bit ^ ((row + col) % 2 == 0)
                    position += 1
        upward = not upward
    return [[bool(cell) for cell in row] for row in grid]


def new_pairing() -> tuple[str, str, str]:
    """Returns a one-off service name, its password and the text Android's scanner expects."""
    letters = string.ascii_letters + string.digits
    name = "devtoggle-" + "".join(secrets.choice(letters) for _ in range(10))
    password = "".join(secrets.choice(letters) for _ in range(12))
    return name, password, f"WIFI:T:ADB;S:{name};P:{password};;"


# ------------------------------------------------------------------- known phones


class KnownPhones:
    """Phones set up or paired here. Only these are connected automatically."""

    def __init__(self, path: Path):
        self.path = path
        try:
            self.phones: dict[str, str] = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            self.phones = {}

    def add(self, serial: str, model: str) -> None:
        if self.phones.get(serial) != (model or self.phones.get(serial, "")):
            self.phones[serial] = model or self.phones.get(serial, "")
            self.save()

    def remove(self, serial: str) -> None:
        if self.phones.pop(serial, None) is not None:
            self.save()

    def save(self) -> None:
        self.path.write_text(json.dumps(self.phones, indent=2), "utf-8")

    def __contains__(self, serial: str | None) -> bool:
        return serial in self.phones


# --------------------------------------------------------------------- controller


class Controller:
    """Watches the phones and does what the window asks. The window only shows `state`."""

    POLL_EVERY = 2
    RETRY_AFTER = 15  # Seconds before trying a phone again after a failed connection.

    def __init__(self) -> None:
        self.adb: Adb | None = None
        self.known = KnownPhones(KNOWN_FILE)
        self.changed = threading.Condition()
        self.version = 0
        self.state: dict = {
            "adb": None, "error": "", "phones": [], "pairing": None, "log": [],
        }
        self.closing = threading.Event()
        self.refreshing = threading.Lock()
        self.names: dict[str, str] = {}
        self.retry_at: dict[str, float] = {}
        self.failures: dict[str, int] = {}
        self.pairing_stop = threading.Event()

    # State

    def publish(self, **changes) -> None:
        with self.changed:
            if any(self.state[key] != value for key, value in changes.items()):
                self.state.update(changes)
                self.version += 1
                self.changed.notify_all()

    def wait_for_change(self, seen: int, timeout: float) -> tuple[int, str | None]:
        """Returns the newest version, and the state as JSON if it is newer than `seen`."""
        with self.changed:
            self.changed.wait_for(lambda: self.version != seen, timeout)
            fresh = self.version != seen
            return self.version, json.dumps(self.state) if fresh else None

    def log(self, text: str) -> None:
        with self.changed:
            entries = self.state["log"] + [{"time": time.strftime("%H:%M:%S"), "text": text}]
            self.publish(log=entries[-100:])

    # Watching for phones

    def poll(self) -> None:
        while not self.closing.is_set():
            try:
                self.refresh(connect=True)
                self.publish(error="")
            except (AdbError, OSError) as error:
                self.publish(error=explain(error))
            self.closing.wait(self.POLL_EVERY)

    def refresh(self, connect: bool = False) -> None:
        with self.refreshing:
            if not self.adb:
                path = find_adb()
                if not path:
                    return
                self.adb = Adb(path)
                self.publish(adb=path)
            devices, services = self.adb.devices(), self.adb.services()
            if connect and self.auto_connect(devices, services):
                devices = self.adb.devices()
            self.publish(phones=self.describe(devices, services))

    def describe(self, devices: list[Device], services: list[Service]) -> list[dict]:
        """One entry per phone, whether it is on USB, on Wi-Fi, both or away."""
        phones = {serial: {"usb": None, "wifi": None} for serial in self.known.phones}
        # Ready connections last, so a stale duplicate never hides a working one.
        for device in sorted(devices, key=lambda d: d.state == "device"):
            if device.serial.startswith("emulator-"):
                continue
            serial = self.adb.hardware_serial(device)
            phone = phones.setdefault(serial, {"usb": None, "wifi": None})
            phone["wifi" if device.wireless else "usb"] = device.state
            if device.state == "device" and serial not in self.names:
                self.names[serial] = self.adb.phone_name(device)
                if serial in self.known:
                    self.known.add(serial, self.names[serial])
        for service in services:
            serial = serial_from_name(service.name)
            if service.kind == CONNECT and serial in phones and phones[serial]["wifi"] != "device":
                phones[serial]["wifi"] = "found"
        return [
            {
                "serial": serial,
                "name": self.name(serial),
                "known": serial in self.known,
                **links,
            }
            for serial, links in phones.items()
        ]

    def name(self, serial: str) -> str:
        return self.names.get(serial) or self.known.phones.get(serial) or "Your phone"

    def auto_connect(self, devices: list[Device], services: list[Service]) -> bool:
        found = {serial_from_name(s.name): s for s in services if s.kind == CONNECT}
        ready = {self.adb.hardware_serial(d) for d in devices if d.state == "device"}
        connected = False
        for serial, service in found.items():
            if serial not in self.known or serial in ready:
                continue
            if time.monotonic() < self.retry_at.get(serial, 0):
                continue
            for device in devices:  # A dead connection under the same name blocks a new one.
                if device.wireless and self.adb.hardware_serial(device) == serial:
                    self.adb.disconnect(device.serial)
            try:
                self.adb.connect_service(service)
                self.failures.pop(serial, None)
                self.log(f"{self.name(serial)} connected over Wi-Fi.")
                connected = True
            except AdbError as error:
                # Phones stay listed for a few seconds after debugging is turned off, so one
                # failure is normal. Try again soon, and only report it if it keeps happening.
                self.failures[serial] = self.failures.get(serial, 0) + 1
                first = self.failures[serial] == 1
                self.retry_at[serial] = time.monotonic() + (3 if first else self.RETRY_AFTER)
                if self.failures[serial] == 3:
                    self.log(f"Couldn't connect to {self.name(serial)}: {error}")
        return connected

    # What the window can ask for. Each returns a message to show.

    def set_up(self, _: dict) -> str:
        if not APK.exists():
            raise AdbError(f"{APK.name} is missing. It belongs next to app.py.")
        wired = [d for d in self.adb.devices() if not d.wireless and not d.serial.startswith("emulator-")]
        ready = [d for d in wired if d.state == "device"]
        if not ready:
            raise AdbError(
                'Unlock the phone, tick "Always allow from this computer" and tap Allow.'
                if wired else "No phone found on USB. Plug it in and turn on USB debugging."
            )
        for device in ready:
            self.adb.install(device.serial, APK)
            self.adb.grant(device.serial)
            self.names[device.serial] = self.adb.phone_name(device)
            self.known.add(device.serial, self.names[device.serial])
            self.adb.open_app(device.serial)
        return f"{' and '.join(self.name(d.serial) for d in ready)} is set up."

    def connect(self, body: dict) -> str:
        serial = body["serial"]
        for service in self.adb.services():
            if service.kind == CONNECT and serial_from_name(service.name) == serial:
                try:
                    self.adb.connect_service(service)
                except AdbError as error:
                    raise AdbError(f"Couldn't connect. Pair it with the QR code first. ({error})") from None
                return f"{self.name(serial)} connected over Wi-Fi."
        raise AdbError("The phone isn't on this Wi-Fi right now. Turn debugging on in the phone app.")

    def turn_off(self, body: dict) -> str:
        """Switches debugging off on the phone itself.

        A plain "adb disconnect" would not last: adb reconnects paired phones within a second.
        """
        serial = body["serial"]
        self.adb.turn_off(self.usable(serial))
        for _ in range(8):
            if all(self.adb.hardware_serial(d) != serial for d in self.adb.devices() if d.state == "device"):
                return f"Debugging is off on {self.name(serial)}. Turn it on again from the phone."
            time.sleep(1)
        raise AdbError("The phone is still connected. Turn debugging off in the phone app.")

    def forget(self, body: dict) -> str:
        name = self.name(body["serial"])
        self.known.remove(body["serial"])
        return f"{name} removed from this list."

    def connect_address(self, body: dict) -> str:
        address = self.check_address(body["address"])
        self.adb.connect(address)
        for device in self.adb.devices():
            if device.serial == address and device.state == "device":
                self.known.add(self.adb.hardware_serial(device), self.adb.phone_name(device))
        return f"Connected to {address}."

    def pair_code(self, body: dict) -> str:
        address = self.check_address(body["address"])
        return self.finish_pairing(self.adb.pair(address, body["code"].strip()), threading.Event())

    @staticmethod
    def check_address(text: str) -> str:
        if not re.fullmatch(r"[\w.\-\[\]:%]+:\d{1,5}", text.strip()):
            raise AdbError("Type the address like 192.168.1.20:37123.")
        return text.strip()

    def screenshot(self, body: dict) -> str:
        picture = self.adb.screenshot(self.usable(body["serial"]))
        SCREENSHOTS.mkdir(exist_ok=True)
        file = SCREENSHOTS / f"{time.strftime('%Y-%m-%d_%H-%M-%S')}.png"
        file.write_bytes(picture)
        os.startfile(file)
        return f"Saved in {SCREENSHOTS.name}\\{file.name}"

    def install(self, serial: str, name: str, apk: Path) -> str:
        self.adb.install(self.usable(serial), apk)
        return f"{name} is installed on {self.name(serial)}."

    def usable(self, serial: str) -> str:
        """adb's name for the phone's best connection. USB wins because it is faster."""
        links = [
            d for d in self.adb.devices()
            if d.state == "device" and self.adb.hardware_serial(d) == serial
        ]
        if not links:
            raise AdbError("The phone isn't connected any more.")
        return min(links, key=lambda d: d.wireless).serial

    # QR pairing

    def pair_start(self, _: dict) -> dict:
        self.pairing_stop.set()
        stop = self.pairing_stop = threading.Event()
        name, password, payload = new_pairing()
        self.publish(pairing={"phase": "waiting", "text": "Waiting for the phone to scan…"})
        threading.Thread(target=self.pair_job, args=(name, password, stop), daemon=True).start()
        return {"qr": ["".join("1" if dark else "0" for dark in row) for row in qr_matrix(payload)]}

    def pair_stop(self, _: dict) -> str:
        self.pairing_stop.set()
        self.publish(pairing=None)
        return ""

    def pair_job(self, name: str, password: str, stop: threading.Event) -> None:
        def say(phase: str, text: str) -> None:
            if not stop.is_set():
                self.publish(pairing={"phase": phase, "text": text})

        try:
            match, started = None, time.monotonic()
            while not match:
                if stop.wait(1) or self.closing.is_set():
                    return
                match = next(
                    (s for s in self.adb.services() if s.kind == PAIRING and s.name == name), None
                )
                if not match and time.monotonic() - started > 60:
                    say("waiting", "Still waiting. Already scanned it? Then this PC can't see the phone: "
                        "turn off any VPN, and allow adb in Windows Firewall.")
            say("working", "Phone found. Pairing…")
            message = self.finish_pairing(self.adb.pair(match.address, password), stop)
            self.log(message)
            self.refresh()
            say("done", message)
        except (AdbError, OSError) as error:
            self.log(explain(error))
            say("error", explain(error))

    def finish_pairing(self, guid: str | None, stop: threading.Event) -> str:
        serial = serial_from_name(guid or "")
        if not serial:
            return "Paired. Now connect to the address shown in the phone app."
        self.known.add(serial, "")
        for _ in range(15):
            for device in self.adb.devices():  # adb often connects by itself after pairing.
                if (device.wireless and device.state == "device"
                        and self.adb.hardware_serial(device) == serial):
                    self.names[serial] = self.adb.phone_name(device)
                    self.known.add(serial, self.names[serial])
                    return f"{self.name(serial)} is paired and connected."
            for service in self.adb.services():
                if service.kind == CONNECT and serial_from_name(service.name) == serial:
                    try:
                        self.adb.connect_service(service)
                    except AdbError:
                        pass  # The phone may need a moment, so the loop tries again.
            if stop.wait(1):
                break
        return "Paired. It connects as soon as wireless debugging is on."


# ------------------------------------------------------------------------- window


class Window(ThreadingHTTPServer):
    """Serves ui.html to an app window on this PC.

    It listens on 127.0.0.1 only, and every address starts with a random key, so neither other
    computers nor websites open in a browser can use it.
    """

    daemon_threads = True
    QUIT_AFTER = 8  # Seconds without an open window. Long enough to survive a reload.

    def __init__(self, controller: Controller):
        super().__init__(("127.0.0.1", 0), Handler)
        self.controller = controller
        self.key = secrets.token_urlsafe(24)
        self.url = f"http://127.0.0.1:{self.server_port}/{self.key}/"
        self.open_pages = 0
        self.last_seen = time.monotonic() + 60  # Time for the browser to start.
        self.actions = {
            "setup": controller.set_up,
            "connect": controller.connect,
            "turn-off": controller.turn_off,
            "forget": controller.forget,
            "connect-address": controller.connect_address,
            "pair-code": controller.pair_code,
            "pair-start": controller.pair_start,
            "pair-stop": controller.pair_stop,
            "screenshot": controller.screenshot,
        }

    def service_actions(self) -> None:  # Called twice a second by serve_forever.
        if self.open_pages:
            self.last_seen = time.monotonic()
        elif time.monotonic() - self.last_seen > self.QUIT_AFTER:
            self.controller.closing.set()
            threading.Thread(target=self.shutdown, daemon=True).start()


class Handler(BaseHTTPRequestHandler):
    server: Window

    def route(self) -> str | None:
        prefix = f"/{self.server.key}/"
        if self.path.startswith(prefix):
            return self.path[len(prefix):]
        self.send_error(404)
        return None

    def do_GET(self) -> None:
        route = self.route()
        if route == "":
            self.reply(UI.read_bytes(), "text/html; charset=utf-8")
        elif route == "events":
            self.stream()
        elif route is not None:
            self.send_error(404)

    def do_POST(self) -> None:
        route = self.route()
        if route is None:
            return
        controller = self.server.controller
        length = int(self.headers.get("Content-Length", 0))
        try:
            if route == "install":
                result = self.receive_apk(length)
            elif action := self.server.actions.get(route):
                body = json.loads(self.rfile.read(length) or b"{}")
                if not controller.adb:
                    raise AdbError("adb was not found on this PC.")
                result = action(body)
                if route not in ("pair-start", "pair-stop"):
                    controller.refresh()
            else:
                self.send_error(404)
                return
            answer = result if isinstance(result, dict) else {"message": result}
            if answer.get("message"):
                controller.log(answer["message"])
            self.reply_json({"ok": True, **answer})
        except (AdbError, OSError) as error:
            controller.log(explain(error))
            self.reply_json({"ok": False, "message": explain(error)})

    def receive_apk(self, length: int) -> str:
        name = Path(unquote(self.headers.get("X-Name", "app.apk"))).name
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder, "app.apk")
            with file.open("wb") as out:
                while length > 0 and (chunk := self.rfile.read(min(length, 1 << 20))):
                    out.write(chunk)
                    length -= len(chunk)
            if not name.lower().endswith(".apk"):
                raise AdbError("That isn't an APK file.")
            return self.server.controller.install(self.headers.get("X-Serial", ""), name, file)

    def stream(self) -> None:
        """Sends the state to the window each time it changes."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with self.server.controller.changed:
            self.server.open_pages += 1
        try:
            seen = -1
            while not self.server.controller.closing.is_set():
                seen, state = self.server.controller.wait_for_change(seen, timeout=2)
                # The empty comment is how we notice that the window was closed.
                self.wfile.write(f"data: {state}\n\n".encode() if state else b":\n\n")
                self.wfile.flush()
        except OSError:
            pass
        finally:
            with self.server.controller.changed:
                self.server.open_pages -= 1

    def reply_json(self, value: dict) -> None:
        self.reply(json.dumps(value).encode(), "application/json")

    def reply(self, content: bytes, kind: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, *_) -> None:
        pass


def open_window(url: str) -> None:
    """Opens a plain app window in Edge or Chrome, or a normal tab in any other browser."""
    folders = [os.environ.get(v) for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    for browser in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
        for folder in filter(None, folders):
            if (program := Path(folder, browser)).exists():
                subprocess.Popen([program, f"--app={url}", "--window-size=500,860", "--no-first-run"])
                return
    webbrowser.open(url)


def main() -> None:
    controller = Controller()
    window = Window(controller)
    threading.Thread(target=controller.poll, daemon=True).start()
    if "--no-window" in sys.argv:
        print(window.url, flush=True)
    else:
        open_window(window.url)
    window.serve_forever()


if __name__ == "__main__":
    main()
