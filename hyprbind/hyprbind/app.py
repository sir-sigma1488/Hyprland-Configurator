"""Точка входа приложения."""

from __future__ import annotations

import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio  # noqa: E402

from .core import paths  # noqa: E402
from .ui.widgets import load_css  # noqa: E402
from .ui.window import MainWindow  # noqa: E402


class HyprBindApp(Adw.Application):
    def __init__(self) -> None:
        super().__init__(
            application_id=paths.APP_ID,
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
        )
        self._window: MainWindow | None = None

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        load_css()
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_a: self.quit())
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<Control>q"])

    def do_activate(self) -> None:
        if self._window is None:
            self._window = MainWindow(self)
        self._window.present()


def main(argv: list[str] | None = None) -> int:
    return HyprBindApp().run(argv if argv is not None else sys.argv)
