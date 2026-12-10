#!/usr/bin/env bash
# Установка NEKOHUD в домашний профиль пользователя (без sudo).
set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
PLUGIN_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/nekohud/plugins"
AUTOSTART_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
DESKTOP_DIR="${XDG_DESKTOP_DIR:-$HOME/Desktop}"

usage() {
    cat <<EOF
Использование: $(basename "$0") [флаги]

  (без флагов)      установить программу, плагины, ярлык в меню и иконку
  --desktop-icon    положить ярлык запуска на рабочий стол
  --autostart       добавить автозапуск при входе в сессию
  --fan-udev        разрешить группе video запись pwmN (управление кулерами, нужен sudo)
  --drivetemp       грузить модуль drivetemp при старте — температуры SATA-дисков (нужен sudo)
  --uninstall       удалить установленное (конфиг остаётся)

Флаги можно комбинировать: $(basename "$0") --desktop-icon --autostart --fan-udev --drivetemp
EOF
}

WANT_ICON=0
WANT_AUTOSTART=0
WANT_FAN_UDEV=0
WANT_DRIVETEMP=0
UNINSTALL=0
for arg in "$@"; do
    case "$arg" in
        --help|-h) usage; exit 0 ;;
        --desktop-icon) WANT_ICON=1 ;;
        --autostart) WANT_AUTOSTART=1 ;;
        --fan-udev) WANT_FAN_UDEV=1 ;;
        --drivetemp) WANT_DRIVETEMP=1 ;;
        --uninstall) UNINSTALL=1 ;;
        *) usage >&2; exit 2 ;;
    esac
done

if [ "$UNINSTALL" = 1 ]; then
    rm -f "$BIN_DIR/nekohud" "$APP_DIR/nekohud.desktop" "$ICON_DIR/nekohud.svg"
    rm -f "$AUTOSTART_DIR/nekohud.desktop" "$DESKTOP_DIR/nekohud.desktop"
    rm -f "$PLUGIN_DIR"/*.py 2>/dev/null || true
    rmdir "$PLUGIN_DIR" 2>/dev/null || true
    command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APP_DIR" 2>/dev/null || true
    echo "NEKOHUD удалён. Конфиг: ${XDG_CONFIG_HOME:-$HOME/.config}/nekohud"
    exit 0
fi

mkdir -p "$BIN_DIR" "$APP_DIR" "$ICON_DIR" "$PLUGIN_DIR"

install -m 755 "$SRC_DIR/nekohud.py"      "$BIN_DIR/nekohud"
install -m 644 "$SRC_DIR/nekohud.desktop" "$APP_DIR/nekohud.desktop"
install -m 644 "$SRC_DIR/nekohud.svg"     "$ICON_DIR/nekohud.svg"
for f in "$SRC_DIR"/plugins/*.py; do
    [ -e "$f" ] || continue
    rm -f "$PLUGIN_DIR/$(basename "$f")"   # не писать сквозь symlink из dev-копии
    install -m 644 "$f" "$PLUGIN_DIR/$(basename "$f")"
done

if [ "$WANT_AUTOSTART" = 1 ]; then
    mkdir -p "$AUTOSTART_DIR"
    sed "s|^Exec=nekohud|Exec=$BIN_DIR/nekohud|" "$SRC_DIR/nekohud.desktop" \
        > "$AUTOSTART_DIR/nekohud.desktop"
    chmod 644 "$AUTOSTART_DIR/nekohud.desktop"
    echo "Автозапуск: $AUTOSTART_DIR/nekohud.desktop"
fi

if [ "$WANT_ICON" = 1 ]; then
    mkdir -p "$DESKTOP_DIR"
    sed "s|^Exec=nekohud|Exec=$BIN_DIR/nekohud|" "$SRC_DIR/nekohud.desktop" \
        > "$DESKTOP_DIR/nekohud.desktop"
    chmod 755 "$DESKTOP_DIR/nekohud.desktop"
    if command -v gio >/dev/null 2>&1; then
        gio set "$DESKTOP_DIR/nekohud.desktop" metadata::trusted true 2>/dev/null || true
    fi
    echo "Ярлык на рабочем столе: $DESKTOP_DIR/nekohud.desktop"
fi

command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APP_DIR" 2>/dev/null || true

if [ "$WANT_FAN_UDEV" = 1 ]; then
    RULE="/etc/udev/rules.d/60-nekohud-fans.rules"
    TMP_RULE="$(mktemp)"
    cat > "$TMP_RULE" <<'RULEEOF'
# NEKOHUD: дать группе video запись в pwmN / pwmN_enable любых hwmon-устройств.
# Правило не привязано к вендору: amdgpu, nouveau, radeon, it87, nct6775 и т.д.
SUBSYSTEM=="hwmon", ACTION=="add|change", RUN+="/bin/sh -c 'for f in /sys/class/hwmon/%k/pwm[0-9]*; do b=${f##*/}; case $b in pwm[0-9]|pwm[0-9][0-9]|pwm[0-9]_enable|pwm[0-9][0-9]_enable) chgrp video $f; chmod g+w $f;; esac; done'"
RULEEOF
    sudo install -m 644 "$TMP_RULE" "$RULE"
    rm -f "$TMP_RULE"
    sudo udevadm control --reload-rules
    sudo udevadm trigger --subsystem-match=hwmon --action=change
    echo "udev-правило: $RULE (группа video может писать pwmN)"
fi

if [ "$WANT_DRIVETEMP" = 1 ]; then
    if sudo modprobe drivetemp 2>/dev/null; then
        echo drivetemp | sudo tee /etc/modules-load.d/nekohud-drivetemp.conf >/dev/null
        echo "drivetemp: загружен, SATA-диски покажут температуру (и при следующей загрузке)"
    else
        echo "drivetemp: не удалось загрузить (нет модуля или диск не поддерживает SMART)" >&2
    fi
fi

echo "Готово: $BIN_DIR/nekohud"
echo "Запуск: nekohud   (повторный запуск — показать/скрыть окно; ярлык NekoHUD в меню программ)"
echo "Проверка данных: nekohud --once"
echo "Кулеры: nekohud --fans   (запись — после ./install.sh --fan-udev)"
