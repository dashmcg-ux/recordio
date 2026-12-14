import argparse
import logging
import signal
import sys
import threading
from logging.handlers import RotatingFileHandler

from . import __version__
from .backends import create_backend, guess_turntable
from .engine import Engine
from .system import Config, config_dir, set_autostart, take_lock

log = logging.getLogger("recordio")


def set_up_logging():
    config_dir().mkdir(parents=True, exist_ok=True)
    handlers = [RotatingFileHandler(config_dir() / "recordio.log", maxBytes=200_000,
                                    backupCount=1, encoding="utf-8")]
    if sys.stderr:  # absent when started without a console on Windows
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(message)s")


def list_devices():
    backend = create_backend()
    backend.rescan()
    guess = guess_turntable(backend.inputs)
    print("Inputs (* = picked automatically):")
    for device in backend.inputs:
        print(f"  {'*' if device == guess else ' '} {device.name}\n      {device.id}")
    print("Outputs:")
    for device in backend.outputs:
        print(f"    {device.name}\n      {device.id}")


def run_without_tray(engine):
    done = threading.Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: done.set())
    engine.start()
    while not done.wait(0.5):
        pass


def main():
    parser = argparse.ArgumentParser(
        prog="recordio", description="Plays your turntable through your speakers.")
    parser.add_argument("--no-tray", action="store_true", help="run without the tray icon")
    parser.add_argument("--list-devices", action="store_true", help="show inputs and outputs")
    parser.add_argument("--autostart", choices=["on", "off"], help="start at login, then exit")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args()

    if args.list_devices:
        return list_devices()
    if args.autostart:
        return set_autostart(args.autostart == "on")

    set_up_logging()
    lock = take_lock()
    if not lock:
        log.warning("Recordio is already running.")
        return 1

    engine = Engine(Config.load(), create_backend())
    try:
        tray = None
        if not args.no_tray:
            try:
                from .tray import Tray
                tray = Tray(engine)
            except Exception as e:  # e.g. no desktop, or no tray support installed
                log.warning("Running without a tray icon: %s", e)
        if tray:
            tray.run()
        else:
            run_without_tray(engine)
    finally:
        if engine._thread.is_alive():
            engine.stop()
        lock.close()


if __name__ == "__main__":
    sys.exit(main())
