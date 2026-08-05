#!/usr/bin/env bash
# Установка HyprBind: запускалка в ~/.local/bin и ярлык в меню приложений.
# Конфиг Hyprland при установке НЕ трогается — подключение появится только
# когда ты сохранишь первый бинд из программы.
#
#   ./install.sh              установить
#   ./install.sh --uninstall  удалить (бинды и копии остаются на месте)

set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="$HOME/.local/bin"
APPS_DIR="$HOME/.local/share/applications"
LAUNCHER="$BIN_DIR/hyprbind"
DESKTOP="$APPS_DIR/dev.sigma.HyprBind.desktop"

red()   { printf '\033[31m%s\033[0m\n' "$*"; }
green() { printf '\033[32m%s\033[0m\n' "$*"; }
info()  { printf '  %s\n' "$*"; }

if [[ "${1:-}" == "--uninstall" ]]; then
	rm -f "$LAUNCHER" "$DESKTOP"
	command -v update-desktop-database >/dev/null && update-desktop-database "$APPS_DIR" 2>/dev/null || true
	green "HyprBind удалён из меню и из ~/.local/bin."
	info "Твои бинды и резервные копии остались в ~/.config/hypr/hyprbind/"
	info "Если хочешь убрать бинды из конфига — сделай это в программе до удаления,"
	info "либо вручную удали блок HyprBind из hyprland.lua."
	exit 0
fi

echo "Проверяю зависимости…"
missing=()
python3 - <<'PY' 2>/dev/null || missing+=("python-gobject / gtk4 / libadwaita")
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk
PY
command -v hyprctl >/dev/null || missing+=("hyprland (hyprctl)")

if ((${#missing[@]})); then
	red "Не хватает: ${missing[*]}"
	info "Поставить: sudo pacman -S --needed python-gobject gtk4 libadwaita"
	exit 1
fi
green "Зависимости на месте."

echo "Ставлю запускалку…"
mkdir -p "$BIN_DIR" "$APPS_DIR"
cat >"$LAUNCHER" <<EOF
#!/usr/bin/env bash
# Сгенерировано install.sh из $SRC
export PYTHONPATH="$SRC\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 -m hyprbind "\$@"
EOF
chmod +x "$LAUNCHER"
info "$LAUNCHER"

echo "Ставлю ярлык в меню приложений…"
sed "s|__EXEC__|$LAUNCHER|" "$SRC/data/dev.sigma.HyprBind.desktop" >"$DESKTOP"
command -v update-desktop-database >/dev/null && update-desktop-database "$APPS_DIR" 2>/dev/null || true
info "$DESKTOP"

green "Готово."
echo
info "Запуск: набери «HyprBind» в rofi (SUPER + R) или выполни: hyprbind"
if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
	red "Внимание: $BIN_DIR не в PATH — из терминала запускай по полному пути."
fi
echo
info "Конфиг Hyprland сейчас не изменён. Блок подключения HyprBind появится"
info "в hyprland.lua только при сохранении первого бинда, и перед этим будет"
info "снята полная резервная копия ~/.config/hypr."
