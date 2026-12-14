"""The tray icon and its menu."""

import logging

import pystray
from PIL import Image, ImageDraw
from pystray import Menu, MenuItem

from . import engine as eng
from .system import autostart_enabled, set_autostart

log = logging.getLogger(__name__)

STATUS = {
    eng.WAITING: "Waiting for a record",
    eng.PLAYING: "Playing",
    eng.STOPPED: "Off",
    eng.NO_INPUT: "Turntable not found: choose it under Input",
    eng.ERROR: "Problem, retrying",
}
LABEL_COLOUR = {
    eng.WAITING: "#8a8f98", eng.PLAYING: "#f5a524", eng.STOPPED: "#3a3d42",
    eng.NO_INPUT: "#e5484d", eng.ERROR: "#e5484d",
}


def draw_icon(state):
    """A record whose centre label shows the state."""
    size = 256
    image = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(image)

    def disc(radius, **style):
        middle = size / 2
        draw.ellipse([middle - radius, middle - radius, middle + radius, middle + radius], **style)

    disc(124, fill="#16171a", outline="#c9ccd1", width=10)
    disc(94, outline="#4b4e55", width=5)
    disc(62, fill=LABEL_COLOUR[state])
    disc(12, fill="#16171a")
    return image.resize((64, 64), Image.LANCZOS)


class Tray:
    def __init__(self, engine):
        self.engine = engine
        self.icon = pystray.Icon("recordio", draw_icon(engine.state), "Recordio",
                                 self._menu())

    def run(self):
        self.icon.run(self._ready)

    def stop(self):
        self.icon.stop()

    def _ready(self, icon):
        icon.visible = True
        self.engine.on_change = self.refresh
        self.engine.start()

    def refresh(self):
        self.icon.icon = draw_icon(self.engine.state)
        self.icon.title = f"Recordio: {self._status()}"[:120]
        self.icon.update_menu()

    def _status(self):
        text = STATUS[self.engine.state]
        return f"{text} ({self.engine.detail})" if self.engine.detail else text

    def _menu(self):
        engine = self.engine

        def mode(label, value):
            return MenuItem(label, lambda: self._do(engine.set_mode, value), radio=True,
                            checked=lambda _: engine.config.mode == value)

        return Menu(
            MenuItem(lambda _: self._status(), None, enabled=False),
            Menu.SEPARATOR,
            mode("Automatic", eng.AUTO),
            mode("Always on", eng.ON),
            mode("Off", eng.OFF),
            Menu.SEPARATOR,
            MenuItem("Input", Menu(lambda: self._devices(
                "Find automatically", engine.backend.inputs, "input", engine.set_input))),
            MenuItem("Output", Menu(lambda: self._devices(
                "System default", engine.backend.outputs, "output", engine.set_output))),
            MenuItem("Learn silence (needle up)", self._calibrate,
                     enabled=lambda _: engine.state in (eng.WAITING, eng.PLAYING)),
            MenuItem("Start at login", self._toggle_autostart,
                     checked=lambda _: autostart_enabled()),
            Menu.SEPARATOR,
            MenuItem("Quit", lambda: self.icon.stop()),
        )

    def _devices(self, default_label, devices, setting, choose):
        def item(label, device_id):
            return MenuItem(label, lambda: self._do(choose, device_id), radio=True,
                            checked=lambda _: getattr(self.engine.config, setting) == device_id)

        yield item(default_label, None)
        for device in devices:
            yield item(device.name, device.id)
        yield Menu.SEPARATOR
        yield MenuItem("Look for new devices", lambda: self.engine.rescan())

    def _do(self, action, value):
        action(value)
        self.icon.update_menu()

    def _toggle_autostart(self):
        set_autostart(not autostart_enabled())
        self.icon.update_menu()

    def _calibrate(self):
        def done(threshold):
            self._notify("That was too loud to be silence. Lift the needle and try again."
                         if threshold is None else
                         f"Done. Anything louder than {threshold:.0f} dB now counts as a record.")

        self._notify("Listening for 3 seconds. Keep the needle up.")
        self.engine.calibrate(done)

    def _notify(self, message):
        try:
            self.icon.notify(message, "Recordio")
        except Exception as e:  # not every Linux desktop supports it
            log.info("%s (no notification: %s)", message, e)
