#!/usr/bin/env bash
# Сборка .deb без debhelper: staging + dpkg-deb.
# Использование: packaging/build_deb.sh [--out DIR]
set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PKG="nekohud"
ARCH="all"
OUT="$SRC_DIR/dist"

while [ $# -gt 0 ]; do
    case "$1" in
        --out) OUT="$2"; shift 2 ;;
        -h|--help) echo "использование: $0 [--out DIR]"; exit 0 ;;
        *) echo "неизвестный флаг: $1" >&2; exit 2 ;;
    esac
done

VERSION="$(sed -n 's/^VERSION = "\(.*\)"/\1/p' "$SRC_DIR/nekohud.py" | head -1)"
if [ -z "$VERSION" ]; then
    echo "не удалось определить VERSION из nekohud.py" >&2
    exit 1
fi

command -v dpkg-deb >/dev/null || { echo "нужен dpkg-deb (dpkg)" >&2; exit 1; }

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

install -d \
    "$STAGE/DEBIAN" \
    "$STAGE/usr/bin" \
    "$STAGE/usr/share/nekohud/plugins" \
    "$STAGE/usr/share/applications" \
    "$STAGE/usr/share/icons/hicolor/scalable/apps" \
    "$STAGE/usr/lib/udev/rules.d" \
    "$STAGE/usr/share/doc/$PKG"

install -m 755 "$SRC_DIR/nekohud.py"     "$STAGE/usr/bin/nekohud"
install -m 644 "$SRC_DIR"/plugins/*.py   "$STAGE/usr/share/nekohud/plugins/"
install -m 644 "$SRC_DIR/nekohud.desktop" "$STAGE/usr/share/applications/nekohud.desktop"
install -m 644 "$SRC_DIR/nekohud.svg"    "$STAGE/usr/share/icons/hicolor/scalable/apps/nekohud.svg"
install -m 644 "$SRC_DIR/README.md"      "$STAGE/usr/share/doc/$PKG/README.md"
install -m 644 "$SRC_DIR/LICENSE"        "$STAGE/usr/share/doc/$PKG/copyright"

# Правило то же, что ставит install.sh --fan-udev, но системно.
cat > "$STAGE/usr/lib/udev/rules.d/60-nekohud-fans.rules" <<'RULE'
# NEKOHUD: дать группе video запись в pwmN / pwmN_enable любых hwmon-устройств.
# Правило не привязано к вендору: amdgpu, nouveau, radeon, it87, nct6775 и т.д.
SUBSYSTEM=="hwmon", ACTION=="add|change", RUN+="/bin/sh -c 'for f in /sys/class/hwmon/%k/pwm[0-9]*; do b=${f##*/}; case $b in pwm[0-9]|pwm[0-9][0-9]|pwm[0-9]_enable|pwm[0-9][0-9]_enable) chgrp video $f; chmod g+w $f;; esac; done'"
RULE

cat > "$STAGE/DEBIAN/postinst" <<'POSTINST'
#!/bin/sh
set -e
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor 2>/dev/null || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications 2>/dev/null || true
fi
if command -v udevadm >/dev/null 2>&1; then
    udevadm control --reload-rules 2>/dev/null || true
    udevadm trigger --subsystem-match=hwmon --action=change 2>/dev/null || true
fi
exit 0
POSTINST

cat > "$STAGE/DEBIAN/postrm" <<'POSTRM'
#!/bin/sh
set -e
if [ "$1" = "remove" ] || [ "$1" = "purge" ]; then
    if command -v udevadm >/dev/null 2>&1; then
        udevadm control --reload-rules 2>/dev/null || true
        udevadm trigger --subsystem-match=hwmon --action=change 2>/dev/null || true
    fi
fi
exit 0
POSTRM
chmod 755 "$STAGE" "$STAGE/DEBIAN/postinst" "$STAGE/DEBIAN/postrm"
chmod 644 "$STAGE/usr/lib/udev/rules.d/60-nekohud-fans.rules"

INSTALLED_SIZE="$(du -sk --exclude=DEBIAN "$STAGE" | cut -f1)"
cat > "$STAGE/DEBIAN/control" <<CONTROL
Package: $PKG
Version: $VERSION
Section: utils
Priority: optional
Architecture: $ARCH
Maintainer: TemplarD <85034279+TemplarD@users.noreply.github.com>
Homepage: https://github.com/TemplarD/nekohud
Installed-Size: $INSTALLED_SIZE
Depends: python3 (>= 3.10), python3-gi, python3-gi-cairo, python3-cairo, python3-psutil, gir1.2-gtk-3.0, gir1.2-ayatanaappindicator3-0.1 | gir1.2-appindicator3-0.1, pciutils, util-linux
Recommends: udisks2, mesa-utils, vulkan-tools
Description: compact HUD for CPU, GPUs, disks and fan control
 NekoHUD is a small always-on-top panel that reads sysfs/proc directly:
 per-socket CPU load and core temperatures, every GPU separately (load,
 temperature, fan, power, VRAM, clocks, clients), disks with temperatures
 and activity, and a plugin that controls fans through hwmon.
CONTROL

mkdir -p "$OUT"
DEB="$OUT/${PKG}_${VERSION}_${ARCH}.deb"
dpkg-deb --root-owner-group --build "$STAGE" "$DEB" >/dev/null
echo "собран: $DEB"
dpkg-deb -I "$DEB" | sed -n '1,12p'
