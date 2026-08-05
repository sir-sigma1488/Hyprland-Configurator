#!/usr/bin/env python3
"""Прогон интерфейса на песочнице со снимками экрана.

Открывает окно, наполняет его тестовыми биндами, поочерёдно показывает все
экраны и диалоги, снимая скриншот каждого, и закрывается. Hyprland при этом
не перезагружается: is_running() принудительно выключен.

Запуск:  HYPRBIND_CONFIG_DIR=/путь/к/песочнице/hypr python3 tests/gui_smoke.py <куда-класть-png>
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

if not os.environ.get("HYPRBIND_CONFIG_DIR"):
    sys.exit("HYPRBIND_CONFIG_DIR обязателен — прогон только на песочнице")

SHOTS = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/hyprbind-shots")
SHOTS.mkdir(parents=True, exist_ok=True)

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import GLib  # noqa: E402

from hyprbind.core import hypr, paths  # noqa: E402

# Никаких обращений к настоящему Hyprland: ни reload, ни правок конфига.
hypr.is_running = lambda: False

from hyprbind.app import HyprBindApp  # noqa: E402
from hyprbind.core.store import Autostart, Bind  # noqa: E402
from hyprbind.ui.app_picker import AppPicker  # noqa: E402
from hyprbind.ui.autostart_dialog import AutostartDialog  # noqa: E402
from hyprbind.ui.bind_dialog import BindDialog  # noqa: E402

SEED = {
    "version": 2,
    "autostart": [
        {"id": "s1", "command": "gtk-launch org.telegram.desktop.desktop",
         "app_name": "Telegram Desktop", "app_id": "org.telegram.desktop.desktop",
         "icon": "org.telegram.desktop", "delay": 0, "enabled": True},
        {"id": "s2", "command": "waybar", "app_name": "Waybar", "app_id": "",
         "icon": "", "delay": 3, "enabled": True},
        {"id": "s3", "command": "nextcloud --background", "app_name": "Nextcloud",
         "app_id": "", "icon": "", "delay": 10, "enabled": False},
    ],
    "binds": [
        {"id": "a1", "key": "K", "mods": ["SUPER"], "action": "exec",
         "command": "gtk-launch code.desktop", "app_name": "Visual Studio Code",
         "app_id": "code.desktop", "icon": "code", "enabled": True},
        {"id": "a2", "key": "T", "mods": ["SUPER", "SHIFT"], "action": "exec",
         "command": "gtk-launch org.telegram.desktop.desktop", "app_name": "Telegram Desktop",
         "app_id": "org.telegram.desktop.desktop", "icon": "telegram", "enabled": True},
        {"id": "a3", "key": "F", "mods": ["SUPER", "ALT"], "action": "exec",
         "command": "gtk-launch firefox.desktop", "app_name": "Firefox",
         "app_id": "firefox.desktop", "icon": "firefox", "enabled": False},
        {"id": "a4", "key": "W", "mods": ["SUPER", "CTRL"], "action": "killactive",
         "command": "", "app_name": "", "app_id": "", "icon": "", "enabled": True},
    ],
}


def shoot(name: str) -> None:
    """Снимок окна приложения по геометрии из hyprctl."""
    try:
        clients = json.loads(
            subprocess.run(["hyprctl", "clients", "-j"], capture_output=True, text=True,
                           check=True, timeout=5).stdout
        )
    except (subprocess.SubprocessError, ValueError, OSError) as exc:
        print(f"  ! не вышло найти окно: {exc}")
        return
    window = next((c for c in clients if c.get("class") == paths.APP_ID), None)
    if not window:
        print("  ! окно не найдено")
        return
    geom = f"{window['at'][0]},{window['at'][1]} {window['size'][0]}x{window['size'][1]}"
    out = SHOTS / f"{name}.png"
    subprocess.run(["grim", "-g", geom, str(out)], check=False, timeout=10)
    print(f"  снимок: {out}")


def main() -> int:
    paths.state_dir().mkdir(parents=True, exist_ok=True)
    paths.binds_json().write_text(json.dumps(SEED, ensure_ascii=False, indent=2), "utf-8")

    app = HyprBindApp()
    steps: list = []

    def next_step(*_a) -> bool:
        if not steps:
            app.quit()
            return False
        label, fn, delay = steps.pop(0)
        print(f"- {label}")
        fn()
        GLib.timeout_add(delay, next_step)
        return False

    def win():
        """Окно создаётся в do_activate, то есть уже после этого обработчика.

        get_active_window() отдаёт только сфокусированное окно и возвращает
        None, если фокус ушёл в сторону, — поэтому берём первое из списка.
        """
        windows = app.get_windows()
        return windows[0] if windows else None

    def on_activate(_app) -> None:
        # Съёмка всегда отдельным шагом: иначе grim успевает раньше отрисовки.
        steps.extend([
            ("снимок «Мои бинды»", lambda: shoot("01-my-binds"), 600),
            ("открыть «Автозапуск»", lambda: win()._stack.set_visible_child_name("autostart"), 900),
            ("снимок «Автозапуск»", lambda: shoot("08-autostart"), 400),
            ("открыть диалог автозапуска", lambda: open_autostart(win()), 900),
            ("снимок диалога автозапуска", lambda: shoot("09-autostart-dialog"), 400),
            ("заполнить автозапуск", fill_autostart, 900),
            ("снимок заполненного автозапуска", lambda: shoot("10-autostart-filled"), 400),
            ("закрыть диалог автозапуска", lambda: holder["auto"].close(), 600),
            ("открыть «Занятые клавиши»", lambda: win()._stack.set_visible_child_name("system"), 800),
            ("снимок «Занятые клавиши»", lambda: shoot("02-system"), 400),
            ("открыть «Копии»", lambda: win()._stack.set_visible_child_name("backups"), 800),
            ("снимок «Копии»", lambda: shoot("03-backups"), 400),
            ("вернуться на «Мои бинды»", lambda: win()._stack.set_visible_child_name("mine"), 600),
            ("открыть диалог бинда", lambda: open_dialog(win()), 900),
            ("снимок пустого диалога", lambda: shoot("04-new-bind"), 400),
            ("открыть выбор приложения", open_picker, 1200),
            ("снимок выбора приложения", lambda: shoot("05-app-picker"), 400),
            ("закрыть выбор", close_top, 800),
            ("заполнить бинд", fill_dialog, 900),
            ("снимок заполненного", lambda: shoot("06-filled"), 400),
            ("поставить конфликтное сочетание", make_conflict, 900),
            ("снимок конфликта", lambda: shoot("07-conflict"), 400),
        ])
        GLib.timeout_add(1200, next_step)

    holder: dict[str, object] = {}

    def open_dialog(window) -> None:
        dialog = BindDialog(
            Bind(),
            window._occupied_map(),
            window.store.internal_conflict,
            lambda _b: None,
            is_new=True,
        )
        holder["dialog"] = dialog
        dialog.present(window)

    def open_autostart(window) -> None:
        dialog = AutostartDialog(
            Autostart(),
            window.store.duplicate_autostart,
            hypr.existing_autostart(),
            lambda _e, _l: None,
            is_new=True,
        )
        holder["auto"] = dialog
        dialog.present(window)

    def fill_autostart() -> None:
        from hyprbind.core.apps import list_apps

        dialog = holder["auto"]
        apps = [a for a in list_apps() if "telegram" in a.id.lower()]
        if apps:
            dialog._apply_app(apps[0])
        dialog._delay_row.set_value(5)

    def open_picker() -> None:
        picker = AppPicker(holder["dialog"]._apply_app)
        holder["picker"] = picker
        picker.present(holder["dialog"])

    def close_top() -> None:
        picker = holder.pop("picker", None)
        if picker is not None:
            picker.close()

    def fill_dialog() -> None:
        from hyprbind.core.apps import list_apps

        dialog = holder["dialog"]
        apps = [a for a in list_apps() if "code" in a.id.lower() or "fire" in a.id.lower()]
        if apps:
            dialog._apply_app(apps[0])
        dialog._apply_capture(["SUPER", "SHIFT"], "N")

    def make_conflict() -> None:
        holder["dialog"]._apply_capture(["SUPER"], "Q")

    app.connect("activate", on_activate)
    return app.run([])


if __name__ == "__main__":
    sys.exit(main())
