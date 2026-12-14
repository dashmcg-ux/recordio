# Recordio

Plays your turntable through your computer's speakers. It waits in the background,
starts playing when you drop the needle, and goes quiet again after the record ends.
It runs on Linux and Windows, and never records or saves any audio.

The only interface is a record icon in the system tray:

| Centre of the record | Meaning |
| --- | --- |
| Grey | Waiting for a record |
| Amber | Playing |
| Dark | Off |
| Red | Turntable not found, or a problem it is retrying |

## Install on Linux

```sh
sudo apt install git   # or dnf / pacman
git clone https://github.com/dashmcg-ux/recordio.git
cd recordio
bash install.sh
```

This works with PipeWire and PulseAudio on Debian, Ubuntu, Mint, Fedora, Arch and
their relatives. It starts Recordio and sets it to start when you log in. After
that you can delete the cloned folder.

**GNOME** hides tray icons unless the *AppIndicator and KStatusNotifierItem Support*
extension is on (Ubuntu includes it). Recordio still works without the icon.

## Install on Windows

Install Python 3.10 or newer, then run `install.cmd`. For automatic start, right-click
the tray icon and tick **Start at login**.

## Sleep

Recordio stops the computer going to sleep by itself while a record is playing, including
while the needle sits in the run-out groove. The screen can still turn off. It can't hear a
record while the computer is asleep, so wake the computer first. On Windows, an app that is
listening to an input can also prevent automatic sleep while it waits; choose **Off** to avoid that.

## Menu

- **Automatic / Always on / Off**: Automatic is the normal setting.
- **Input / Output**: the turntable socket and the speakers. Recordio looks for a line-in
  or USB turntable by itself, and never picks a microphone, which could cause feedback.
- **Learn silence**: measures the background noise for 3 seconds and sets the trigger
  level just above it. Use it with the needle up and the turntable switched on.
- **Start at login**

## If something is wrong

**It doesn't start playing, or the sound is very quiet.** On Linux, line-in can be muted
or turned down on a new system. Open your sound settings (or `pavucontrol`, *Input Devices*),
choose **Line In**, unmute it and raise the level. Then use **Learn silence**.

**It plays when nothing is on.** Use **Learn silence**.

**It stops during quiet music.** Raise `hold_seconds` in the settings file.

**You hear everything twice.** Something else is also playing the input: close Audacity, and
on Windows turn off *Listen to this device* for the line-in.

Settings and the log are in `~/.config/recordio/` on Linux and `%APPDATA%\Recordio\` on
Windows. Quit Recordio before editing `config.json`:

| Setting | Default | Meaning |
| --- | --- | --- |
| `threshold_db` | -60 | How loud counts as a record playing |
| `hold_seconds` | 30 | Silence before it goes back to waiting |

From a terminal, `recordio --list-devices` shows the inputs and outputs, and
`recordio --no-tray` runs without the icon. On Linux the program is in
`~/.local/share/recordio/venv/bin/`.

## Uninstall

Turn off **Start at login** and quit, then delete:

- Linux: `~/.local/share/recordio`, `~/.local/share/applications/recordio.desktop` and
  `~/.config/recordio`
- Windows: `%LOCALAPPDATA%\Recordio`, `%APPDATA%\Recordio` and the Start menu shortcut

## Development

```sh
python -m unittest discover tests
```

`dsp.py` decides whether a record is playing and smooths the audio, `backends.py` talks to
the sound system, `engine.py` connects the two, `awake.py` blocks sleep, and `tray.py` is the icon. On GitHub, each push
also runs a pretend record through a real Linux sound server.
