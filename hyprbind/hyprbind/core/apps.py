"""Список установленных приложений (.desktop) для выбора в GUI."""

from __future__ import annotations

import shutil
from dataclasses import dataclass

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio  # noqa: E402

# Кодовые подстановки из спецификации .desktop — в голой команде они мусор.
FIELD_CODES = ("%f", "%F", "%u", "%U", "%d", "%D", "%n", "%N", "%i", "%c", "%k", "%v", "%m")


@dataclass(frozen=True)
class App:
    id: str
    name: str
    command: str
    icon_name: str
    description: str

    @property
    def search_text(self) -> str:
        return f"{self.name}\n{self.description}\n{self.command}\n{self.id}".casefold()


def _clean_commandline(raw: str) -> str:
    if not raw:
        return ""
    parts = []
    for token in raw.split():
        # flatpak --file-forwarding обрамляет аргументы маркерами @@ / @@u
        if token in ("@@", "@@u"):
            continue
        for code in FIELD_CODES:
            token = token.replace(code, "")
        if token:
            parts.append(token)
    return " ".join(parts).strip()


def launch_command(info: Gio.AppInfo) -> str:
    """Команда запуска приложения.

    gtk-launch запускает по .desktop-файлу и уважает Terminal=, DBusActivatable=
    и flatpak-обёртки, поэтому предпочитаем его. Иначе — очищенная Exec-строка.
    """
    app_id = info.get_id() or ""
    if app_id and shutil.which("gtk-launch"):
        return f"gtk-launch {app_id}"
    return _clean_commandline(info.get_commandline() or "")


def _icon_name(info: Gio.AppInfo) -> str:
    icon = info.get_icon()
    if icon is None:
        return "application-x-executable"
    if isinstance(icon, Gio.ThemedIcon):
        names = icon.get_names()
        return names[0] if names else "application-x-executable"
    if isinstance(icon, Gio.FileIcon):
        path = icon.get_file().get_path()
        return path or "application-x-executable"
    return "application-x-executable"


def list_apps() -> list[App]:
    """Видимые в меню приложения, отсортированные по имени."""
    result: list[App] = []
    seen: set[str] = set()
    for info in Gio.AppInfo.get_all():
        if not info.should_show():
            continue
        app_id = info.get_id() or ""
        if app_id in seen:
            continue
        seen.add(app_id)
        command = launch_command(info)
        if not command:
            continue
        result.append(
            App(
                id=app_id,
                name=info.get_display_name() or info.get_name() or app_id,
                command=command,
                icon_name=_icon_name(info),
                description=info.get_description() or "",
            )
        )
    result.sort(key=lambda a: a.name.casefold())
    return result
