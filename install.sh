#!/usr/bin/env bash
# Установка NEKOHUD в домашний профиль пользователя (без sudo).
set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
AUTOSTART_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
DESKTOP_DIR="${XDG_DESKTOP_DIR:-$HOME/Desktop}"

usage() {
    cat <<EOF
Использование: $(basename "$0") [флаги]

  (без флагов)      установить программу, ярлык в меню и иконку
  --desktop-icon    положить ярлык запуска на рабочий стол
  --autostart       добавить автозапуск при входе в сессию
  --uninstall       удалить установленное (конфиг остаётся)

Флаги можно комбинировать: $(basename "$0") --desktop-icon --autostart
EOF
}

WANT_ICON=0
WANT_AUTOSTART=0
UNINSTALL=0
for arg in "$@"; do
    case "$arg" in
        --help|-h) usage; exit 0 ;;
        --desktop-icon) WANT_ICON=1 ;;
        --autostart) WANT_AUTOSTART=1 ;;
        --uninstall) UNINSTALL=1 ;;
        *) usage >&2; exit 2 ;;
    esac
done

if [ "$UNINSTALL" = 1 ]; then
    rm -f "$BIN_DIR/nekohud" "$APP_DIR/nekohud.desktop" "$ICON_DIR/nekohud.svg"
    rm -f "$AUTOSTART_DIR/nekohud.desktop" "$DESKTOP_DIR/nekohud.desktop"
    command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APP_DIR" 2>/dev/null || true
    echo "NEKOHUD удалён. Конфиг: ${XDG_CONFIG_HOME:-$HOME/.config}/nekohud"
    exit 0
fi

mkdir -p "$BIN_DIR" "$APP_DIR" "$ICON_DIR"

install -m 755 "$SRC_DIR/nekohud.py"      "$BIN_DIR/nekohud"
install -m 644 "$SRC_DIR/nekohud.desktop" "$APP_DIR/nekohud.desktop"
install -m 644 "$SRC_DIR/nekohud.svg"     "$ICON_DIR/nekohud.svg"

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

echo "Готово: $BIN_DIR/nekohud"
echo "Запуск: nekohud   (повторный запуск — показать/скрыть окно; ярлык NekoHUD в меню программ)"
echo "Проверка данных: nekohud --once"
