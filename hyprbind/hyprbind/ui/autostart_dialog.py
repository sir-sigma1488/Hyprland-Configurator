"""Диалог добавления и правки программы в автозапуске."""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ..core import store  # noqa: E402
from ..core.apps import App  # noqa: E402
from .app_picker import AppPicker  # noqa: E402
from .widgets import esc, icon_image  # noqa: E402


class AutostartDialog(Adw.Dialog):
    def __init__(
        self,
        entry: store.Autostart,
        duplicate: Callable[[store.Autostart], store.Autostart | None],
        already_in_config: list[str],
        on_save: Callable[[store.Autostart, bool], None],
        is_new: bool,
    ) -> None:
        super().__init__(
            title="Добавить в автозапуск" if is_new else "Изменить автозапуск",
            content_width=560,
            content_height=620,
        )
        self._entry = entry.copy()
        self._duplicate = duplicate
        self._already = already_in_config
        self._on_save = on_save
        self._updating = False
        self._app_command = ""

        self._build()
        self._sync()

    def _build(self) -> None:
        self._save_button = Gtk.Button(label="Сохранить")
        self._save_button.add_css_class("suggested-action")
        self._save_button.connect("clicked", self._on_save_clicked)

        cancel = Gtk.Button(label="Отмена")
        cancel.connect("clicked", lambda _b: self.close())

        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        header.pack_start(cancel)
        header.pack_end(self._save_button)

        page = Adw.PreferencesPage()

        what = Adw.PreferencesGroup(title="Что запускать при входе в сессию")
        self._app_row = Adw.ActionRow(
            title="Приложение",
            subtitle="Нажми, чтобы выбрать из списка установленных",
            activatable=True,
        )
        self._app_icon = icon_image("application-x-executable", 32)
        self._app_row.add_prefix(self._app_icon)
        self._app_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        self._app_row.connect("activated", lambda *_a: AppPicker(self._apply_app).present(self))
        what.add(self._app_row)

        self._command_row = Adw.EntryRow(title="Команда")
        self._command_row.add_css_class("bind-mono")
        self._command_row.connect("changed", self._on_command_changed)
        what.add(self._command_row)
        page.add(what)

        when = Adw.PreferencesGroup(
            title="Когда",
            description="Задержка полезна, если программе нужно дождаться панели или сети.",
        )
        self._delay_row = Adw.SpinRow(
            title="Задержка перед запуском",
            subtitle="в секундах",
            adjustment=Gtk.Adjustment(lower=0, upper=store.MAX_DELAY, step_increment=1, page_increment=5),
        )
        self._delay_row.connect("notify::value", self._on_delay_changed)
        when.add(self._delay_row)

        self._launch_row = Adw.SwitchRow(
            title="Запустить сразу после сохранения",
            subtitle="Иначе программа стартует при следующем входе в сессию",
            active=True,
        )
        when.add(self._launch_row)
        page.add(when)

        check = Adw.PreferencesGroup(title="Проверка")
        self._preview_row = Adw.ActionRow(title="Выполнится")
        self._preview_row.set_subtitle_lines(2)
        self._preview_row.add_css_class("bind-mono")
        check.add(self._preview_row)

        self._warning = Adw.ActionRow(title="")
        self._warning.add_prefix(Gtk.Image.new_from_icon_name("dialog-warning-symbolic"))
        self._warning.set_title_lines(3)
        self._warning.set_visible(False)
        check.add(self._warning)
        page.add(check)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(page)
        self.set_child(toolbar)

    # --- синхронизация --------------------------------------------------

    def _sync(self) -> None:
        self._updating = True
        try:
            self._command_row.set_text(self._entry.command)
            self._delay_row.set_value(self._entry.delay)
            if self._entry.app_name:
                self._app_row.set_subtitle(esc(self._entry.app_name))
            parent_had = self._app_icon.get_parent() is not None
            new_icon = icon_image(self._entry.icon or "application-x-executable", 32)
            if parent_had:
                self._app_row.remove(self._app_icon)
                self._app_row.add_prefix(new_icon)
            self._app_icon = new_icon
        finally:
            self._updating = False
        self._refresh()

    def _apply_app(self, app: App) -> None:
        self._entry.app_id = app.id
        self._entry.app_name = app.name
        self._entry.icon = app.icon_name
        self._entry.command = app.command
        self._app_command = app.command
        self._sync()

    def _on_command_changed(self, *_a) -> None:
        if self._updating:
            return
        self._entry.command = self._command_row.get_text().strip()
        if self._entry.app_id and self._entry.command != self._app_command:
            self._entry.app_name = self._entry.command
        self._refresh()

    def _on_delay_changed(self, *_a) -> None:
        if self._updating:
            return
        self._entry.delay = int(self._delay_row.get_value())
        self._refresh()

    def _refresh(self) -> None:
        problem = ""
        try:
            self._entry.validate()
        except store.BindError as exc:
            problem = str(exc)

        self._preview_row.set_subtitle(esc(self._entry.effective_command) or "команда не указана")

        warning = problem
        if not warning:
            twin = self._duplicate(self._entry)
            if twin:
                warning = f"Такая же команда уже в автозапуске: «{twin.description}»."
            elif any(self._entry.command.strip() in line for line in self._already):
                warning = (
                    "Похоже, это уже запускается из твоего hyprland.lua. "
                    "Добавишь — программа стартует дважды."
                )

        self._warning.set_visible(bool(warning))
        self._warning.set_title(esc(warning))
        self._save_button.set_sensitive(not problem)

    def _on_save_clicked(self, *_a) -> None:
        try:
            self._entry.validate()
        except store.BindError:
            return
        if not self._entry.app_name:
            self._entry.app_name = self._entry.command
        self.close()
        self._on_save(self._entry, self._launch_row.get_active())
