"""Диалог создания и редактирования бинда."""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gtk  # noqa: E402

from ..core import store  # noqa: E402
from ..core.apps import App  # noqa: E402
from .app_picker import AppPicker  # noqa: E402
from .widgets import esc, icon_image, keycap_box  # noqa: E402

# Клавиши-модификаторы сами по себе биндом быть не могут.
MODIFIER_KEYVALS = {
    Gdk.KEY_Shift_L, Gdk.KEY_Shift_R, Gdk.KEY_Control_L, Gdk.KEY_Control_R,
    Gdk.KEY_Alt_L, Gdk.KEY_Alt_R, Gdk.KEY_Super_L, Gdk.KEY_Super_R,
    Gdk.KEY_Meta_L, Gdk.KEY_Meta_R, Gdk.KEY_Hyper_L, Gdk.KEY_Hyper_R,
    Gdk.KEY_Caps_Lock, Gdk.KEY_Num_Lock, Gdk.KEY_ISO_Level3_Shift,
}


def mods_from_state(state: Gdk.ModifierType) -> list[str]:
    mods = []
    if state & Gdk.ModifierType.SUPER_MASK:
        mods.append("SUPER")
    if state & Gdk.ModifierType.CONTROL_MASK:
        mods.append("CTRL")
    if state & Gdk.ModifierType.ALT_MASK:
        mods.append("ALT")
    if state & Gdk.ModifierType.SHIFT_MASK:
        mods.append("SHIFT")
    return mods


class KeyCaptureDialog(Adw.Dialog):
    """Ловит одно нажатие и отдаёт модификаторы + клавишу."""

    def __init__(self, on_captured: Callable[[list[str], str], None]) -> None:
        super().__init__(title="Запись сочетания", content_width=460, content_height=300)
        self._on_captured = on_captured

        status = Adw.StatusPage(
            icon_name="input-keyboard-symbolic",
            title="Нажми сочетание клавиш",
            description=(
                "Например Super + Shift + K.\n\n"
                "Если сочетание уже занято в Hyprland, оно сюда не долетит — "
                "тогда закрой это окно (Esc) и задай модификаторы кнопками вручную."
            ),
        )
        header = Adw.HeaderBar(show_end_title_buttons=True)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(status)
        self.set_child(toolbar)

        controller = Gtk.EventControllerKey()
        controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        controller.connect("key-pressed", self._on_key)
        self.add_controller(controller)

    def _on_key(self, _controller, keyval, _keycode, state) -> bool:
        if keyval in MODIFIER_KEYVALS:
            return True
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        name = Gdk.keyval_name(keyval)
        if not name:
            return True
        self.close()
        self._on_captured(mods_from_state(state), store.normalize_key(name))
        return True


class BindDialog(Adw.Dialog):
    """Создание нового или правка существующего бинда."""

    def __init__(
        self,
        bind: store.Bind,
        occupied: dict[tuple[int, str], str],
        internal_conflict: Callable[[store.Bind], store.Bind | None],
        on_save: Callable[[store.Bind], None],
        is_new: bool,
    ) -> None:
        super().__init__(
            title="Новый бинд" if is_new else "Изменить бинд",
            content_width=560,
            content_height=640,
        )
        self._bind = bind.copy()
        self._occupied = occupied
        self._internal_conflict = internal_conflict
        self._on_save = on_save
        self._action_ids = list(store.ACTIONS.keys())

        self._build()
        self._sync_from_bind()

    # --- построение интерфейса -----------------------------------------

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

        # --- действие ---
        action_group = Adw.PreferencesGroup(title="Что должно произойти")
        model = Gtk.StringList()
        for action_id in self._action_ids:
            model.append(store.ACTIONS[action_id][0])
        self._action_row = Adw.ComboRow(title="Действие", model=model)
        self._action_row.connect("notify::selected", self._on_action_changed)
        action_group.add(self._action_row)

        self._app_row = Adw.ActionRow(
            title="Приложение",
            subtitle="Нажми, чтобы выбрать из списка установленных",
            activatable=True,
        )
        self._app_icon = icon_image("application-x-executable", 32)
        self._app_row.add_prefix(self._app_icon)
        self._app_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        self._app_row.connect("activated", self._on_pick_app)
        action_group.add(self._app_row)

        self._command_row = Adw.EntryRow(title="Команда")
        self._command_row.add_css_class("bind-mono")
        self._command_row.connect("changed", self._on_command_changed)
        action_group.add(self._command_row)
        page.add(action_group)

        # --- сочетание ---
        combo_group = Adw.PreferencesGroup(
            title="Сочетание клавиш",
            description="Отметь модификаторы и укажи клавишу — или нажми «Записать».",
        )

        mods_row = Adw.ActionRow(title="Модификаторы")
        mods_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0, valign=Gtk.Align.CENTER)
        mods_box.add_css_class("linked")
        self._mod_buttons: dict[str, Gtk.ToggleButton] = {}
        for mod in store.MODIFIERS:
            button = Gtk.ToggleButton(label=store.MOD_LABELS[mod])
            button.connect("toggled", self._on_mods_changed)
            mods_box.append(button)
            self._mod_buttons[mod] = button
        mods_row.add_suffix(mods_box)
        combo_group.add(mods_row)

        self._key_row = Adw.EntryRow(title="Клавиша")
        self._key_row.add_css_class("bind-mono")
        self._key_row.connect("changed", self._on_key_changed)
        capture = Gtk.Button(
            icon_name="input-keyboard-symbolic",
            tooltip_text="Записать нажатие",
            valign=Gtk.Align.CENTER,
        )
        capture.add_css_class("flat")
        capture.connect("clicked", self._on_capture)
        self._key_row.add_suffix(capture)
        combo_group.add(self._key_row)
        page.add(combo_group)

        # --- предпросмотр ---
        preview_group = Adw.PreferencesGroup(title="Проверка")
        self._preview_row = Adw.ActionRow(title="Получится")
        self._preview_holder = Gtk.Box(valign=Gtk.Align.CENTER)
        self._preview_row.add_suffix(self._preview_holder)
        preview_group.add(self._preview_row)

        self._warning = Adw.ActionRow(title="")
        self._warning.add_prefix(Gtk.Image.new_from_icon_name("dialog-warning-symbolic"))
        self._warning.set_visible(False)
        preview_group.add(self._warning)
        page.add(preview_group)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(page)
        self.set_child(toolbar)

    # --- синхронизация модели и виджетов -------------------------------

    def _sync_from_bind(self) -> None:
        self._updating = True
        try:
            self._action_row.set_selected(self._action_ids.index(self._bind.action))
            self._command_row.set_text(self._bind.command)
            self._key_row.set_text(self._bind.key)
            for mod, button in self._mod_buttons.items():
                button.set_active(mod in self._bind.mods)
            self._update_app_row()
        finally:
            self._updating = False
        self._refresh()

    def _update_app_row(self) -> None:
        if self._bind.app_name:
            self._app_row.set_subtitle(esc(self._bind.app_name))
            self._app_row.set_title("Приложение")
        else:
            self._app_row.set_subtitle("Нажми, чтобы выбрать из списка установленных")
        icon = self._bind.icon or "application-x-executable"
        parent = self._app_icon.get_parent()
        new_icon = icon_image(icon, 32)
        if parent is not None:
            self._app_row.remove(self._app_icon)
            self._app_row.add_prefix(new_icon)
        self._app_icon = new_icon

    def _on_action_changed(self, *_args) -> None:
        if getattr(self, "_updating", False):
            return
        self._bind.action = self._action_ids[self._action_row.get_selected()]
        self._refresh()

    def _on_command_changed(self, *_args) -> None:
        if getattr(self, "_updating", False):
            return
        self._bind.command = self._command_row.get_text().strip()
        # Команду правили руками — она больше не «то самое приложение».
        if self._bind.app_id and self._bind.command != self._app_command:
            self._bind.app_name = self._bind.command
        self._refresh()

    def _on_key_changed(self, *_args) -> None:
        if getattr(self, "_updating", False):
            return
        self._bind.key = self._key_row.get_text().strip()
        self._refresh()

    def _on_mods_changed(self, *_args) -> None:
        if getattr(self, "_updating", False):
            return
        self._bind.mods = [m for m, b in self._mod_buttons.items() if b.get_active()]
        self._refresh()

    _app_command = ""

    def _on_pick_app(self, *_args) -> None:
        AppPicker(self._apply_app).present(self)

    def _apply_app(self, app: App) -> None:
        self._bind.app_id = app.id
        self._bind.app_name = app.name
        self._bind.icon = app.icon_name
        self._bind.command = app.command
        self._app_command = app.command
        self._bind.action = "exec"
        self._sync_from_bind()

    def _on_capture(self, *_args) -> None:
        KeyCaptureDialog(self._apply_capture).present(self)

    def _apply_capture(self, mods: list[str], key: str) -> None:
        self._bind.mods = mods
        self._bind.key = key
        self._sync_from_bind()

    # --- валидация и предпросмотр --------------------------------------

    def _refresh(self) -> None:
        is_exec = self._bind.action == "exec"
        self._app_row.set_visible(is_exec)
        self._command_row.set_visible(is_exec)

        child = self._preview_holder.get_first_child()
        while child is not None:
            self._preview_holder.remove(child)
            child = self._preview_holder.get_first_child()

        problem = ""
        try:
            self._bind.validate()
        except store.BindError as exc:
            problem = str(exc)

        if self._bind.key:
            parts = [store.MOD_LABELS[m] for m in self._bind.ordered_mods] + [self._bind.key]
            self._preview_holder.append(keycap_box(parts))
            self._preview_row.set_subtitle(esc(self._bind.description))
        else:
            self._preview_row.set_subtitle("клавиша не выбрана")

        warning = problem
        if not warning and not self._bind.mods:
            warning = (
                "Без модификаторов бинд перехватит клавишу во всей системе — "
                "печатать этой клавишей станет нельзя."
            )
        if not warning:
            duplicate = self._internal_conflict(self._bind)
            if duplicate:
                warning = f"Это сочетание уже занято другим биндом HyprBind: «{duplicate.description}»."
            else:
                owner = self._occupied.get((self._bind.modmask, self._bind.key.casefold()))
                if owner:
                    warning = (
                        f"Сочетание уже используется в твоём hyprland.lua ({owner}). "
                        "Сохранить можно, но сработать может старый бинд."
                    )

        self._warning.set_visible(bool(warning))
        self._warning.set_title(esc(warning))
        self._warning.set_title_lines(3)
        self._save_button.set_sensitive(not problem)

    def _on_save_clicked(self, *_args) -> None:
        try:
            self._bind.key = store.normalize_key(self._bind.key)
            self._bind.validate()
        except store.BindError:
            return
        if self._bind.action != "exec":
            self._bind.app_name = ""
            self._bind.app_id = ""
            self._bind.icon = ""
            self._bind.command = ""
        elif not self._bind.app_name:
            self._bind.app_name = self._bind.command
        self.close()
        self._on_save(self._bind)
