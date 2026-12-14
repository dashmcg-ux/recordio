#!/usr/bin/env bash
# Installs Recordio for the current user on Linux, starts it, and sets it to
# start at login. Safe to run again to update. Use --no-start to only install.
set -euo pipefail
cd "$(dirname "$0")"

if [ "$(id -u)" = 0 ]; then
    echo "Run this as your normal user, without sudo. It asks for sudo when needed." >&2
    exit 1
fi

echo "Installing system packages (asks for your password)..."
if command -v apt-get >/dev/null; then
    sudo apt-get update
    sudo apt-get install -y python3-venv python3-gi gir1.2-ayatanaappindicator3-0.1 pulseaudio-utils
elif command -v dnf >/dev/null; then
    sudo dnf install -y python3 python3-gobject gtk3 libayatana-appindicator-gtk3 pulseaudio-utils
elif command -v pacman >/dev/null; then
    sudo pacman -S --needed --noconfirm python python-gobject gtk3 libayatana-appindicator libpulse
else
    echo "Unknown distribution. Install these yourself, then carry on: Python 3.10+ with venv,"
    echo "PyGObject, GTK 3, Ayatana AppIndicator, and pactl/parec/pacat."
fi

app="${XDG_DATA_HOME:-$HOME/.local/share}/recordio"
pkill -u "$(id -u)" -f "$app/venv/bin/" || true

# System site packages give the app access to the desktop's own tray support.
python3 -m venv --clear --system-site-packages "$app/venv"
"$app/venv/bin/python" -m pip install --quiet .

menu="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$menu"
cat > "$menu/recordio.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Recordio
Comment=Plays your turntable through your speakers
Exec="$app/venv/bin/python" -m recordio
Icon=audio-card
Categories=AudioVideo;Audio;
Terminal=false
EOF

# Away from this folder, so that Python uses the installed copy.
cd "$HOME"
if [ "${1:-}" != "--no-start" ]; then
    "$app/venv/bin/python" -m recordio --autostart on
    setsid "$app/venv/bin/python" -m recordio >/dev/null 2>&1 </dev/null &
    echo "Recordio is running and will start when you log in."
fi
echo
"$app/venv/bin/python" -m recordio --list-devices || true
