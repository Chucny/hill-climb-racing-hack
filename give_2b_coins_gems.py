#!/usr/bin/env python3
"""Give Hill Climb Racing 2,000,000,000 coins and 2,000,000,000 gems.

Works on Windows 11 with the Microsoft Store version of Hill Climb Racing.

Just double-click this file. It will:
  * find settings.dat for the current Windows user and for every other
    local user it is allowed to read (generic paths, no hardcoded names),
  * close the game if it is running,
  * back up each save next to this script (or in %TEMP%),
  * write coins = 2,000,000,000 and gems = 2,000,000,000 using the game's
    real UWP registry value type (100000004),
  * reopen every save and verify both numbers.

Only the Python standard library is used, so there is nothing to pip install.
Requires Python 3.8+ and the Microsoft Store build of the game.

Optional:
    python give_2b_coins_gems.py --save PATH   edit a specific settings.dat
    python give_2b_coins_gems.py --no-pause    do not wait at the end
"""

from __future__ import annotations

import argparse
import ctypes
import datetime as dt
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes as w
from pathlib import Path

if os.name != "nt":
    raise SystemExit("This script only works on Windows.")

if sys.version_info < (3, 8):
    raise SystemExit("Python 3.8 or newer is required.")

AMOUNT = 2_000_000_000
GAME_EXE = "HillClimbRacing.exe"
PACKAGE_GLOB = "FINGERSOFT.HILLCLIMBRACING_*"
USER_DEFAULTS = r"LocalState\UserDefaults"

TYPE_INT32 = 100_000_004  # game's custom UWP setting: int32 + 8-byte stamp
KEY_READ = 0x20019
KEY_ALL_ACCESS = 0xF003F
ERROR_FILE_NOT_FOUND = 2
ERROR_ACCESS_DENIED = 5
ERROR_SHARING_VIOLATION = 32
CREATE_NO_WINDOW = 0x08000000

_advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

_advapi32.RegLoadAppKeyW.argtypes = [
    w.LPCWSTR,
    ctypes.POINTER(w.HKEY),
    w.DWORD,
    w.DWORD,
    w.DWORD,
]
_advapi32.RegLoadAppKeyW.restype = w.LONG

_advapi32.RegOpenKeyExW.argtypes = [
    w.HKEY,
    w.LPCWSTR,
    w.DWORD,
    w.DWORD,
    ctypes.POINTER(w.HKEY),
]
_advapi32.RegOpenKeyExW.restype = w.LONG

_advapi32.RegCreateKeyExW.argtypes = [
    w.HKEY,
    w.LPCWSTR,
    w.DWORD,
    w.LPWSTR,
    w.DWORD,
    w.DWORD,
    ctypes.c_void_p,
    ctypes.POINTER(w.HKEY),
    ctypes.POINTER(w.DWORD),
]
_advapi32.RegCreateKeyExW.restype = w.LONG

_advapi32.RegCloseKey.argtypes = [w.HKEY]
_advapi32.RegCloseKey.restype = w.LONG

_advapi32.RegQueryValueExW.argtypes = [
    w.HKEY,
    w.LPCWSTR,
    ctypes.c_void_p,
    ctypes.POINTER(w.DWORD),
    ctypes.c_void_p,
    ctypes.POINTER(w.DWORD),
]
_advapi32.RegQueryValueExW.restype = w.LONG

_advapi32.RegSetValueExW.argtypes = [
    w.HKEY,
    w.LPCWSTR,
    w.DWORD,
    w.DWORD,
    ctypes.c_void_p,
    w.DWORD,
]
_advapi32.RegSetValueExW.restype = w.LONG


def _fail(code: int, what: str) -> None:
    try:
        text = ctypes.FormatError(code).strip() or f"WinError {code}"
    except Exception:
        text = f"WinError {code}"
    hint = ""
    if code == ERROR_SHARING_VIOLATION:
        hint = " (the game still has the save open)"
    elif code == ERROR_ACCESS_DENIED:
        hint = " (access denied)"
    error = PermissionError if code == ERROR_ACCESS_DENIED else OSError
    raise error(code, f"{what}: {text}{hint}")


class Hive:
    """A settings.dat hive loaded privately, without administrator rights."""

    def __init__(self, path: Path, access: int) -> None:
        self.path = Path(path)
        self._hkey: w.HKEY | None = None
        last_code = ERROR_SHARING_VIOLATION
        for attempt in range(10):
            hkey = w.HKEY()
            code = _advapi32.RegLoadAppKeyW(
                str(self.path), ctypes.byref(hkey), access, 0, 0
            )
            if code == 0:
                self._hkey = hkey
                return
            last_code = code
            if code == ERROR_SHARING_VIOLATION and attempt < 9:
                time.sleep(0.5)  # let Windows release the file after the game closes
                continue
            break
        _fail(last_code, f"Cannot open save {self.path}")

    @property
    def handle(self) -> w.HKEY:
        if self._hkey is None:
            raise RuntimeError("hive is closed")
        return self._hkey

    def close(self) -> None:
        if self._hkey is not None:
            _advapi32.RegCloseKey(self._hkey)
            self._hkey = None

    def __enter__(self) -> "Hive":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


def _saves_in(local_app_data: Path) -> list[Path]:
    packages = local_app_data / "Packages"
    try:
        if not packages.is_dir():
            return []
        return sorted(packages.glob(f"{PACKAGE_GLOB}/Settings/settings.dat"))
    except OSError:
        return []


def find_saves() -> list[Path]:
    """Find every accesssible HCR save, current user first."""
    saves: list[Path] = []
    seen: set[str] = set()

    def add(path: Path) -> None:
        try:
            if not path.is_file():
                return
            key = os.path.normcase(str(path.resolve()))
        except OSError:
            return
        if key not in seen:
            seen.add(key)
            saves.append(path)

    # Current user (works even if their profile is not under C:\Users).
    local = os.environ.get("LOCALAPPDATA")
    if local:
        for path in _saves_in(Path(local)):
            add(path)

    # Every other local profile, so one file works for any Windows user.
    users_root = Path(os.environ.get("SystemDrive", "C:") + "\\Users")
    try:
        profiles = sorted(users_root.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        profiles = []
    skipped = {"public", "default", "default user", "all users"}
    for profile in profiles:
        if profile.name.lower() in skipped:
            continue
        try:
            if not profile.is_dir():
                continue
        except OSError:
            continue
        for path in _saves_in(profile / "AppData" / "Local"):
            add(path)

    return saves


def profile_label(save: Path) -> str:
    """Name of the Windows user owning a save, for display only."""
    parts = save.parts
    lowered = [part.lower() for part in parts]
    if "users" in lowered:
        index = lowered.index("users")
        if index + 1 < len(parts):
            return parts[index + 1]
    return os.environ.get("USERNAME") or "current user"


def make_backup(save: Path) -> Path:
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    label = "".join(
        char if char.isalnum() or char in "-_" else "_"
        for char in profile_label(save)
    )
    bases = [
        Path(__file__).resolve().parent / "backups",
        Path(tempfile.gettempdir()) / "hcr_2b_backups",
    ]
    last_error: OSError | None = None
    for base in bases:
        dest = base / f"{stamp}_{label}"
        try:
            dest.mkdir(parents=True, exist_ok=True)
            if any(dest.iterdir()):
                dest = base / f"{stamp}_{label}_{os.getpid()}"
                dest.mkdir(parents=True, exist_ok=True)
            copied = 0
            for suffix in ("", ".LOG1", ".LOG2"):
                source = Path(str(save) + suffix)
                if source.exists():
                    shutil.copy2(source, dest / source.name)
                    copied += 1
            if copied == 0:
                raise OSError(f"nothing to back up at {save}")
            return dest
        except OSError as exc:
            last_error = exc
    raise OSError(f"Could not back up {save}: {last_error}")


def game_running() -> bool:
    try:
        result = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {GAME_EXE}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=15,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return GAME_EXE.lower() in result.stdout.lower()


def _wait_for_game_exit(seconds: float) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if not game_running():
            return True
        time.sleep(0.5)
    return not game_running()


def close_game() -> bool:
    """Close the game so its hive can be written; True when it is gone."""
    if not game_running():
        return True
    print(f"{GAME_EXE} is running - closing it so the save can be edited...")
    subprocess.run(
        ["taskkill", "/IM", GAME_EXE],
        capture_output=True,
        creationflags=CREATE_NO_WINDOW,
    )
    if _wait_for_game_exit(10):
        return True
    subprocess.run(
        ["taskkill", "/F", "/IM", GAME_EXE],
        capture_output=True,
        creationflags=CREATE_NO_WINDOW,
    )
    return _wait_for_game_exit(15)


def open_key(
    hive: Hive, subkey: str, access: int = KEY_READ, create: bool = False
) -> w.HKEY:
    key = w.HKEY()
    if create:
        disposition = w.DWORD()
        code = _advapi32.RegCreateKeyExW(
            hive.handle,
            subkey,
            0,
            None,
            0,
            access,
            None,
            ctypes.byref(key),
            ctypes.byref(disposition),
        )
    else:
        code = _advapi32.RegOpenKeyExW(
            hive.handle, subkey, 0, access, ctypes.byref(key)
        )
    if code != 0:
        _fail(code, f"Cannot open key {subkey}")
    return key


def query_value(key: w.HKEY, name: str) -> tuple[int, bytes]:
    typ = w.DWORD()
    size = w.DWORD()
    code = _advapi32.RegQueryValueExW(
        key, name, None, ctypes.byref(typ), None, ctypes.byref(size)
    )
    if code != 0:
        _fail(code, f"Cannot read {name}")
    buffer = ctypes.create_string_buffer(max(1, size.value))
    code = _advapi32.RegQueryValueExW(
        key, name, None, ctypes.byref(typ), buffer, ctypes.byref(size)
    )
    if code != 0:
        _fail(code, f"Cannot read {name}")
    return typ.value, buffer.raw[: size.value]


def set_value(key: w.HKEY, name: str, typ: int, data: bytes) -> None:
    buffer = ctypes.create_string_buffer(bytes(data))
    code = _advapi32.RegSetValueExW(key, name, 0, typ, buffer, len(data))
    if code != 0:
        _fail(code, f"Cannot write {name}")


def _filetime_now() -> bytes:
    delta = dt.datetime.now(dt.timezone.utc) - dt.datetime(
        1601, 1, 1, tzinfo=dt.timezone.utc
    )
    ticks = (delta.days * 86_400 + delta.seconds) * 10_000_000
    ticks += delta.microseconds * 10
    return ticks.to_bytes(8, "little")


def edit_save(save: Path, amount: int) -> tuple[Path, dict[str, tuple[int | None, int]]]:
    backup = make_backup(save)
    changes: dict[str, tuple[int | None, int]] = {}
    with Hive(save, KEY_ALL_ACCESS) as hive:
        key = open_key(hive, USER_DEFAULTS, KEY_ALL_ACCESS, create=True)
        try:
            for name in ("coins", "gems"):
                try:
                    typ, old = query_value(key, name)
                except OSError as exc:
                    if exc.args and exc.args[0] == ERROR_FILE_NOT_FOUND:
                        typ, old = TYPE_INT32, b""
                    else:
                        raise
                if typ != TYPE_INT32:
                    print(f"  note: {name} used type {typ}, rewriting as {TYPE_INT32}")
                before = (
                    int.from_bytes(old[:4], "little", signed=True)
                    if len(old) >= 4
                    else None
                )
                trailer = old[4:] if len(old) == 12 else _filetime_now()
                set_value(
                    key, name, TYPE_INT32, struct.pack("<i", amount) + trailer
                )
                changes[name] = (before, amount)
        finally:
            _advapi32.RegCloseKey(key)

    # Closing the hive flushes it; reopen and read both values back.
    with Hive(save, KEY_READ) as hive:
        key = open_key(hive, USER_DEFAULTS, KEY_READ)
        try:
            for name in ("coins", "gems"):
                typ, data = query_value(key, name)
                actual = int.from_bytes(data[:4], "little", signed=True)
                if typ != TYPE_INT32 or len(data) != 12 or actual != amount:
                    raise OSError(
                        f"verification failed for {name}: {actual} (type {typ})"
                    )
        finally:
            _advapi32.RegCloseKey(key)
    return backup, changes


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        add_help=True,
        description="Double-click helper: 2,000,000,000 coins + gems in "
        "Hill Climb Racing (Microsoft Store).",
    )
    parser.add_argument(
        "--save",
        type=Path,
        metavar="PATH",
        help="edit this settings.dat instead of auto-detecting saves",
    )
    parser.add_argument(
        "--no-pause",
        action="store_true",
        help="do not wait for Enter before closing the console",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    print("Hill Climb Racing  ->  2,000,000,000 coins + 2,000,000,000 gems")
    print("=" * 66)

    saves = [args.save] if args.save else find_saves()
    if not saves:
        print("\nNo Hill Climb Racing save was found.")
        print("Start the Microsoft Store version once, close it, then run this again.")
        return 2

    print(f"\nSave files found: {len(saves)}")
    for save in saves:
        print(f"  {profile_label(save)}: {save}")

    if not close_game():
        print(f"\nERROR: {GAME_EXE} is still running. Close it and try again.")
        return 3

    updated = 0
    for save in saves:
        print(f"\n{profile_label(save)}: {save}")
        try:
            backup, changes = edit_save(save, AMOUNT)
        except PermissionError as exc:
            print(f"  SKIPPED: {exc}")
            print("  Log in as this Windows user, or run this file as administrator.")
            continue
        except OSError as exc:
            print(f"  FAILED: {exc}")
            continue
        updated += 1
        print(f"  backup: {backup}")
        for name, (before, after) in changes.items():
            old_text = "missing" if before is None else f"{before:,}"
            print(f"  {name}: {old_text} -> {after:,}   [verified]")

    print("\n" + "=" * 66)
    if updated:
        print(
            f"DONE: {updated} save file(s) now hold "
            f"{AMOUNT:,} coins and {AMOUNT:,} gems."
        )
        print("Launch Hill Climb Racing and check the main screen.")
        return 0
    print("No save file could be updated.")
    return 1


if __name__ == "__main__":
    exit_code = 1
    try:
        exit_code = main()
    except KeyboardInterrupt:
        print("\nCancelled.")
        exit_code = 130
    except Exception as exc:
        print(f"\nERROR: {exc}")
        exit_code = 1
    finally:
        if "--no-pause" not in sys.argv:
            try:
                if sys.stdin and sys.stdin.isatty():
                    input("\nPress Enter to close this window...")
            except (EOFError, OSError):
                pass
    raise SystemExit(exit_code)
