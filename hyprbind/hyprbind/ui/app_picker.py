"""Диалог выбора приложения из списка установленных."""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ..core.apps import App, list_apps  # noqa: E402
from .widgets import icon_image  # noqa: E402


class AppPicker(Adw.Dialog):
    def __init__(self, on_choose: Callable[[App], None]) -> None:
        super().__init__(title="Выбор приложения", content_width=520, content_height=620)
        self._on_choose = on_choose
        self._apps = list_apps()
        self._query = ""

        self._search = Gtk.SearchEntry(placeholder_text="Поиск приложения…", hexpand=True)
        self._search.connect("search-changed", self._on_search)
        self._search.connect("activate", self._activate_first)

        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._list.add_css_class("boxed-list")
        self._list.set_filter_func(self._filter)
        self._list.connect("row-activated", self._on_row_activated)

        for app in self._apps:
            self._list.append(self._make_row(app))

        self._empty = Adw.StatusPage(
            icon_name="system-search-symbolic",
            title="Ничего не найдено",
            description="Попробуй другое название",
        )
        self._empty.set_visible(False)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.set_margin_top(6)
        content.set_margin_bottom(12)
        content.set_margin_start(12)
        content.set_margin_end(12)
        content.append(self._list)
        content.append(self._empty)

        scroller = Gtk.ScrolledWindow(vexpand=True)
        scroller.set_child(content)

        header = Adw.HeaderBar()
        header.set_title_widget(self._search)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(scroller)
        self.set_child(toolbar)
        self.set_focus(self._search)

    def _make_row(self, app: App) -> Gtk.ListBoxRow:
        row = Adw.ActionRow(title=app.name, subtitle=app.command, activatable=True)
        row.add_prefix(icon_image(app.icon_name, 32))
        row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        row._app = app  # noqa: SLF001 — привязываем модель к строке
        return row

    def _filter(self, row: Gtk.ListBoxRow) -> bool:
        if not self._query:
            return True
        return all(word in row._app.search_text for word in self._query.split())

    def _on_search(self, entry: Gtk.SearchEntry) -> None:
        self._query = entry.get_text().casefold().strip()
        self._list.invalidate_filter()
        has_any = any(self._filter(row) for row in self._visible_rows())
        self._list.set_visible(has_any)
        self._empty.set_visible(not has_any)

    def _visible_rows(self):
        row = self._list.get_first_child()
        while row is not None:
            if isinstance(row, Gtk.ListBoxRow):
                yield row
            row = row.get_next_sibling()

    def _activate_first(self, _entry) -> None:
        for row in self._visible_rows():
            if self._filter(row):
                self._on_row_activated(self._list, row)
                return

    def _on_row_activated(self, _list, row: Gtk.ListBoxRow) -> None:
        self.close()
        self._on_choose(row._app)
