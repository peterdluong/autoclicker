#!/bin/sh
# Set up the autoclicker on a new Raspberry Pi / Debian machine.
# Waydroid itself is installed separately.
set -e
here=$(cd "$(dirname "$0")" && pwd)

sudo apt install python3-opencv python3-pil.imagetk python3-evdev grim adb ffmpeg

# Mouse input: lets group `input` create a virtual pointer. Any program running
# as a member of that group can then inject mouse and keyboard input.
echo 'KERNEL=="uinput", GROUP="input", MODE="0660", OPTIONS+="static_node=uinput"' |
    sudo tee /etc/udev/rules.d/99-uinput.rules >/dev/null
sudo usermod -aG input "$(id -un)"
sudo modprobe uinput
sudo udevadm control --reload
sudo udevadm trigger /dev/uinput

mkdir -p "$HOME/Desktop"
cat > "$HOME/Desktop/autoclicker.desktop" <<END
[Desktop Entry]
Type=Application
Name=Autoclicker
Comment=Image-detecting autoclicker for Waydroid
Exec=/usr/bin/python3 "$here/app.py"
Path=$here
Icon=input-mouse
Terminal=false
Categories=Utility;
END
chmod +x "$HOME/Desktop/autoclicker.desktop"
echo "Done. Log out and back in if you were not already in the input group."
