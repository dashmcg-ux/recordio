"""Stops the computer going to sleep by itself while a record is playing.

Only automatic sleep is blocked: the screen can still turn off, and choosing Sleep
yourself still works. The system drops the block if Recordio exits or crashes.
"""

import logging
import os
import sys

log = logging.getLogger(__name__)

REASON = "Playing a record"


class KeepAwake:
    """Call set() from one thread only: Windows ties the request to the thread."""

    def __init__(self):
        self._on = False
        self._block, self._unblock = (
            (_windows_block, _windows_unblock) if sys.platform == "win32"
            else (_linux_block, _linux_unblock))
        self._held = None

    def set(self, on):
        if on == self._on:
            return
        self._on = on
        try:
            if on:
                self._held = self._block()
            else:
                self._unblock(self._held)
                self._held = None
        except Exception as e:  # never let this interrupt the music
            log.warning("Could not %s automatic sleep: %s", "block" if on else "allow", e)


# --- Windows -----------------------------------------------------------------

_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


def _execution_state(flags):
    import ctypes
    call = ctypes.windll.kernel32.SetThreadExecutionState
    call.argtypes, call.restype = [ctypes.c_uint32], ctypes.c_uint32
    previous = call(flags)
    if not previous:
        raise OSError("Windows refused the request")
    return previous


def _windows_block():
    _execution_state(_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED)


def _windows_unblock(_held):
    _execution_state(_ES_CONTINUOUS)


# --- Linux -------------------------------------------------------------------
# Desktops disagree on who handles sleep, so ask each service that might:
#   GNOME, Cinnamon, MATE: the session manager
#   KDE, Xfce:             the freedesktop power manager
#   others:                systemd-logind

_GNOME = ("org.gnome.SessionManager", "/org/gnome/SessionManager", "org.gnome.SessionManager")
_POWER = ("org.freedesktop.PowerManagement", "/org/freedesktop/PowerManagement/Inhibit",
          "org.freedesktop.PowerManagement.Inhibit")
_GNOME_SUSPEND = 4


def _session_call(service, method, signature, *args):
    from gi.repository import Gio, GLib
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    return bus.call_sync(*service, method, GLib.Variant(signature, args), None,
                         Gio.DBusCallFlags.NO_AUTO_START, 2000).unpack()


def _logind_block():
    from gi.repository import Gio, GLib
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
    reply, files = bus.call_with_unix_fd_list_sync(
        "org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager",
        "Inhibit", GLib.Variant("(ssss)", ("idle", "Recordio", REASON, "block")),
        GLib.VariantType("(h)"), Gio.DBusCallFlags.NONE, 2000, None)
    return files.get(reply.unpack()[0])  # blocked until this file is closed


def _linux_block():
    """Returns the functions that undo each block."""
    undo, problems = [], []

    def gnome():
        cookie, = _session_call(_GNOME, "Inhibit", "(susu)", "recordio", 0, REASON,
                                _GNOME_SUSPEND)
        return lambda: _session_call(_GNOME, "Uninhibit", "(u)", cookie)

    def power():
        cookie, = _session_call(_POWER, "Inhibit", "(ss)", "Recordio", REASON)
        return lambda: _session_call(_POWER, "UnInhibit", "(u)", cookie)

    def logind():
        file = _logind_block()
        return lambda: os.close(file)

    for block in (gnome, power, logind):
        try:
            undo.append(block())
        except Exception as e:  # normal: no desktop has all three
            problems.append(f"{block.__name__}: {e}")
    if not undo:
        raise OSError("; ".join(problems))
    return undo


def _linux_unblock(held):
    for undo in held or []:
        try:
            undo()
        except Exception as e:
            log.debug("Releasing a sleep block failed: %s", e)
