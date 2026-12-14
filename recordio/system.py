"""Settings file, start-at-login, and the only-one-copy lock."""

import json
import logging
import os
import sys
from dataclasses import asdict, dataclass, fields
from pathlib import Path

log = logging.getLogger(__name__)

WINDOWS = sys.platform == "win32"


def config_dir():
    override = os.environ.get("RECORDIO_HOME")
    if override:
        return Path(override)
    if WINDOWS:
        return Path(os.environ["APPDATA"]) / "Recordio"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "recordio"


@dataclass
class Config:
    mode: str = "auto"
    input: str | None = None  # None = find the turntable automatically
    output: str | None = None  # None = system default speakers
    threshold_db: float = -60.0  # louder than this counts as a record playing
    hold_seconds: float = 30.0  # silence before the speakers are released

    @classmethod
    def load(cls):
        try:
            saved = json.loads((config_dir() / "config.json").read_text("utf-8"))
            config = cls(**{f.name: saved[f.name] for f in fields(cls) if f.name in saved})
            config.threshold_db = float(config.threshold_db)
            config.hold_seconds = float(config.hold_seconds)
            if config.mode not in ("auto", "on", "off"):
                config.mode = "auto"
            return config
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError) as e:
            log.warning("Ignoring unreadable settings: %s", e)
        return cls()

    def save(self):
        path = config_dir() / "config.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(asdict(self), indent=2), "utf-8")
        temporary.replace(path)


def take_lock():
    """Return an open lock file, or None if Recordio is already running."""
    config_dir().mkdir(parents=True, exist_ok=True)
    handle = open(config_dir() / "lock", "a+")
    try:
        if WINDOWS:
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


# --- start at login ----------------------------------------------------------

_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _desktop_file():
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "autostart" / "recordio.desktop"


def autostart_enabled():
    if not WINDOWS:
        return _desktop_file().exists()
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            winreg.QueryValueEx(key, "Recordio")
        return True
    except FileNotFoundError:
        return False


def set_autostart(enabled):
    if WINDOWS:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                python = Path(sys.executable).with_name("pythonw.exe")
                winreg.SetValueEx(key, "Recordio", 0, winreg.REG_SZ,
                                  f'"{python}" -m recordio')
            else:
                try:
                    winreg.DeleteValue(key, "Recordio")
                except FileNotFoundError:
                    pass
    elif enabled:
        _desktop_file().parent.mkdir(parents=True, exist_ok=True)
        _desktop_file().write_text(
            "[Desktop Entry]\nType=Application\nName=Recordio\n"
            "Comment=Plays your turntable through your speakers\n"
            f'Exec="{sys.executable}" -m recordio\nTerminal=false\n', "utf-8")
    else:
        _desktop_file().unlink(missing_ok=True)
