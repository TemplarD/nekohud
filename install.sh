#!/usr/bin/env bash
# Установка NEKOHUD в домашний профиль пользователя (без sudo).
set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
AUTOSTART_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"

usage() {
    cat <<EOF
Использование: $(basename "$0") [--autostart | --uninstall]

  (без флагов)   установить программу, ярлык и иконку
  --autostart    плюс автозапуск при входе в сессию
  --uninstall    удалить установленные файлы (конфиг остаётся)
EOF
}

do_uninstall() {
    rm -f "$BIN_DIR/nekohud" "$APP_DIR/nekohud.desktop" "$ICON_DIR/nekohud.svg"
    rm -f "$AUTOSTART_DIR/nekohud.desktop"
    command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APP_DIR" 2>/dev/null || true
    echo "NEKOHUD удалён. Конфиг: ${XDG_CONFIG_HOME:-$HOME/.config}/nekohud"
    exit 0
}

case "${1:-}" in
    --help|-h) usage; exit 0 ;;
    --uninstall) do_uninstall ;;
    --autostart|"") ;;
    *) usage >&2; exit 2 ;;
esac

mkdir -p "$BIN_DIR" "$APP_DIR" "$ICON_DIR"

install -m 755 "$SRC_DIR/nekohud.py"     "$BIN_DIR/nekohud"
install -m 644 "$SRC_DIR/nekohud.desktop" "$APP_DIR/nekohud.desktop"
install -m 644 "$SRC_DIR/nekohud.svg"     "$ICON_DIR/nekohud.svg"

if [ "${1:-}" = "--autostart" ]; then
    mkdir -p "$AUTOSTART_DIR"
    sed "s|^Exec=nekohud|Exec=$BIN_DIR/nekohud|" "$SRC_DIR/nekohud.desktop" \
        > "$AUTOSTART_DIR/nekohud.desktop"
    chmod 644 "$AUTOSTART_DIR/nekohud.desktop"
    echo "Автозапуск: $AUTOSTART_DIR/nekohud.desktop"
fi

command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APP_DIR" 2>/dev/null || true

echo "Готово: $BIN_DIR/nekohud"
echo "Запуск: nekohud   (повторный запуск — показать/скрыть окно)"
echo "Проверка данных: nekohud --once"
