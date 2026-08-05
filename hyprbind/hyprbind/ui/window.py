"""Главное окно HyprBind."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from ..core import backup, hypr, paths, store  # noqa: E402
from .autostart_dialog import AutostartDialog  # noqa: E402
from .bind_dialog import BindDialog  # noqa: E402
from .widgets import bind_keycaps, error_dialog, flat_button, icon_image, keycap_box  # noqa: E402

esc = GLib.markup_escape_text

ACTION_ICONS = {
    "killactive": "window-close-symbolic",
    "fullscreen": "view-fullscreen-symbolic",
    "float": "focus-windows-symbolic",
    "pseudo": "view-grid-symbolic",
}

BACKUP_REASONS = {
    "save": "сохранение бинда",
    "manual": "вручную",
    "pre-restore": "перед восстановлением",
    "before-detach": "перед отключением",
}


def mask_to_names(mask: int) -> list[str]:
    return [name for name, bit in store.MOD_MASKS.items() if mask & bit]


def _stack_with_empty(content: Gtk.Widget, empty: Gtk.Widget) -> Gtk.Stack:
    """Страница, которая показывает либо список, либо заглушку «пусто»."""
    stack = Gtk.Stack()
    stack.add_named(content, "list")
    stack.add_named(empty, "empty")
    return stack


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application) -> None:
        super().__init__(application=app, title="HyprBind", default_width=940, default_height=720)
        self.store = store.Store().load()
        self._busy = False
        self._banner_detail = ""
        self._mine_rows: list[Gtk.Widget] = []
        self._backup_rows: list[Gtk.Widget] = []
        self._autostart_rows: list[Gtk.Widget] = []
        self._foreign_rows: list[Gtk.Widget] = []

        self._toasts = Adw.ToastOverlay()
        self._stack = Adw.ViewStack()
        self._stack.add_titled_with_icon(
            self._build_mine_page(), "mine", "Мои бинды", "input-keyboard-symbolic"
        )
        self._stack.add_titled_with_icon(
            self._build_autostart_page(), "autostart", "Автозапуск", "media-playback-start-symbolic"
        )
        self._stack.add_titled_with_icon(
            self._build_system_page(), "system", "Занятые клавиши", "view-list-symbolic"
        )
        self._stack.add_titled_with_icon(
            self._build_backups_page(), "backups", "Копии", "document-revert-symbolic"
        )
        self._stack.set_visible_child_name("mine")
        self._stack.connect("notify::visible-child-name", self._on_page_changed)

        self._toasts.set_child(self._build_shell())
        self.set_content(self._toasts)

        self._install_actions()
        self.refresh_mine()
        self.refresh_autostart()
        self.refresh_status()

    def _build_shell(self) -> Gtk.Widget:
        add_button = Gtk.Button(
            child=Adw.ButtonContent(icon_name="list-add-symbolic", label="Добавить")
        )
        add_button.add_css_class("suggested-action")
        add_button.connect("clicked", lambda _b: self.add_current())

        menu = Gio.Menu()
        first = Gio.Menu()
        first.append("Сделать резервную копию сейчас", "win.backup-now")
        first.append("Перезагрузить Hyprland", "win.reload")
        menu.append_section(None, first)
        second = Gio.Menu()
        second.append("Открыть папку HyprBind", "win.open-folder")
        second.append("Отключить HyprBind от конфига", "win.detach")
        menu.append_section(None, second)
        third = Gio.Menu()
        third.append("О программе", "win.about")
        menu.append_section(None, third)

        header = Adw.HeaderBar()
        header.set_title_widget(
            Adw.ViewSwitcher(stack=self._stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        )
        header.pack_start(add_button)
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu))

        self._banner = Adw.Banner(revealed=False, button_label="Подробнее")
        self._banner.connect("button-clicked", self._on_banner_clicked)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.add_top_bar(self._banner)
        toolbar.set_content(self._stack)
        return toolbar

    # --- действия окна --------------------------------------------------

    def _install_actions(self) -> None:
        for name, handler in (
            ("backup-now", self._action_backup_now),
            ("reload", self._action_reload),
            ("open-folder", self._action_open_folder),
            ("detach", self._action_detach),
            ("about", self._action_about),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", handler)
            self.add_action(action)

    def _action_backup_now(self, *_a) -> None:
        snap = backup.create("manual")
        self.refresh_backups()
        self.toast(f"Копия создана: {snap.human_time} ({snap.file_count} файлов)")

    def _action_reload(self, *_a) -> None:
        ok, out = hypr.reload()
        self.toast("Hyprland перезагружен" if ok else f"Не вышло: {out}")
        self.refresh_status()

    def _action_open_folder(self, *_a) -> None:
        paths.state_dir().mkdir(parents=True, exist_ok=True)
        Gio.AppInfo.launch_default_for_uri(
            GLib.filename_to_uri(str(paths.state_dir()), None), None
        )

    def _action_detach(self, *_a) -> None:
        dialog = Adw.AlertDialog(
            heading="Отключить HyprBind?",
            body=(
                "Блок подключения будет убран из hyprland.lua, и бинды, созданные "
                "здесь, перестанут работать. Сами бинды и резервные копии останутся "
                "на диске — подключить обратно можно в любой момент."
            ),
        )
        dialog.add_response("cancel", "Отмена")
        dialog.add_response("detach", "Отключить")
        dialog.set_response_appearance("detach", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", self._on_detach_response)
        dialog.present(self)

    def _on_detach_response(self, _dialog, response: str) -> None:
        if response != "detach":
            return
        backup.create("before-detach")
        if hypr.remove_include():
            hypr.reload()
            self.toast("HyprBind отключён от конфига")
        else:
            self.toast("HyprBind и так не был подключён")
        self.refresh_status()
        self.refresh_backups()

    def _action_about(self, *_a) -> None:
        Adw.AboutDialog(
            application_name="HyprBind",
            application_icon="input-keyboard",
            version="1.0",
            comments=(
                "Горячие клавиши Hyprland без ручной правки конфига.\n\n"
                f"Главный конфиг: {paths.main_config()}\n"
                f"Файл биндов: {paths.generated_config()}\n"
                f"Копии: {paths.backups_dir()}"
            ),
        ).present(self)

    # --- страница «мои бинды» -------------------------------------------

    def _build_mine_page(self) -> Gtk.Widget:
        self._mine_group = Adw.PreferencesGroup(title="Бинды, созданные здесь")
        page = Adw.PreferencesPage()
        page.add(self._mine_group)

        empty = Adw.StatusPage(
            icon_name="input-keyboard-symbolic",
            title="Пока пусто",
            description=(
                "Нажми «Добавить», выбери приложение и сочетание клавиш.\n"
                "Твой hyprland.lua при этом не правится — бинды живут в отдельном файле."
            ),
        )
        button = Gtk.Button(label="Добавить первый бинд", halign=Gtk.Align.CENTER)
        button.add_css_class("pill")
        button.add_css_class("suggested-action")
        button.connect("clicked", lambda _b: self.add_bind())
        empty.set_child(button)

        self._mine_stack = _stack_with_empty(page, empty)
        return self._mine_stack

    def refresh_mine(self) -> None:
        for row in self._mine_rows:
            self._mine_group.remove(row)
        self._mine_rows = []

        for bind in self.store.binds:
            row = Adw.ActionRow(title=esc(bind.description), subtitle=esc(bind.detail))
            row.set_subtitle_lines(1)
            icon = bind.icon or ACTION_ICONS.get(bind.action, "application-x-executable")
            row.add_prefix(icon_image(icon, 32))
            row.add_suffix(bind_keycaps(bind))

            switch = Gtk.Switch(
                active=bind.enabled,
                valign=Gtk.Align.CENTER,
                tooltip_text="Включить или выключить бинд",
            )
            switch.connect("state-set", self._on_toggle, bind.id)
            row.add_suffix(switch)

            edit = flat_button("document-edit-symbolic", "Изменить")
            edit.connect("clicked", self._on_edit, bind.id)
            row.add_suffix(edit)

            delete = flat_button("user-trash-symbolic", "Удалить")
            delete.connect("clicked", self._on_delete, bind.id)
            row.add_suffix(delete)

            self._mine_group.add(row)
            self._mine_rows.append(row)

        self._mine_stack.set_visible_child_name("list" if self.store.binds else "empty")

    # --- страница «автозапуск» -------------------------------------------

    def _build_autostart_page(self) -> Gtk.Widget:
        self._autostart_group = Adw.PreferencesGroup(
            title="Запускается при входе в сессию",
            description="Добавлено через HyprBind. Изменения вступят в силу при следующем входе.",
        )
        self._foreign_group = Adw.PreferencesGroup(
            title="Уже прописано в твоём hyprland.lua",
            description="Только для справки — эти строки HyprBind не трогает.",
        )
        page = Adw.PreferencesPage()
        page.add(self._autostart_group)
        page.add(self._foreign_group)
        self._autostart_page = page

        empty = Adw.StatusPage(
            icon_name="media-playback-start-symbolic",
            title="Автозапуск пуст",
            description=(
                "Добавь программу — она будет стартовать сама при входе в Hyprland.\n"
                "То, что уже прописано в твоём конфиге, останется работать как работало."
            ),
        )
        button = Gtk.Button(label="Добавить программу", halign=Gtk.Align.CENTER)
        button.add_css_class("pill")
        button.add_css_class("suggested-action")
        button.connect("clicked", lambda _b: self.add_autostart())
        empty.set_child(button)

        self._autostart_stack = _stack_with_empty(page, empty)
        return self._autostart_stack

    def refresh_autostart(self) -> None:
        for row in self._autostart_rows:
            self._autostart_group.remove(row)
        self._autostart_rows = []
        for row in self._foreign_rows:
            self._foreign_group.remove(row)
        self._foreign_rows = []

        for entry in self.store.autostart:
            row = Adw.ActionRow(title=esc(entry.description), subtitle=esc(entry.detail))
            row.set_subtitle_lines(1)
            row.add_prefix(icon_image(entry.icon or "application-x-executable", 32))

            play = flat_button("media-playback-start-symbolic", "Запустить сейчас")
            play.connect("clicked", self._on_launch_now, entry.id)
            row.add_suffix(play)

            switch = Gtk.Switch(
                active=entry.enabled,
                valign=Gtk.Align.CENTER,
                tooltip_text="Включить или выключить автозапуск",
            )
            switch.connect("state-set", self._on_autostart_toggle, entry.id)
            row.add_suffix(switch)

            edit = flat_button("document-edit-symbolic", "Изменить")
            edit.connect("clicked", self._on_autostart_edit, entry.id)
            row.add_suffix(edit)

            delete = flat_button("user-trash-symbolic", "Удалить")
            delete.connect("clicked", self._on_autostart_delete, entry.id)
            row.add_suffix(delete)

            self._autostart_group.add(row)
            self._autostart_rows.append(row)

        foreign = hypr.existing_autostart()
        for command in foreign:
            row = Adw.ActionRow(title=esc(command))
            row.set_title_lines(2)
            row.add_prefix(Gtk.Image.new_from_icon_name("text-x-script-symbolic"))
            self._foreign_group.add(row)
            self._foreign_rows.append(row)

        self._autostart_group.set_visible(bool(self.store.autostart))
        self._foreign_group.set_visible(bool(foreign))
        has_any = bool(self.store.autostart) or bool(foreign)
        self._autostart_stack.set_visible_child_name("list" if has_any else "empty")

    def add_autostart(self) -> None:
        AutostartDialog(
            store.Autostart(),
            self.store.duplicate_autostart,
            hypr.existing_autostart(),
            self._save_autostart,
            is_new=True,
        ).present(self)

    def _on_autostart_edit(self, _button, entry_id: str) -> None:
        entry = self.store.find_autostart(entry_id)
        if not entry:
            return
        AutostartDialog(
            entry,
            self.store.duplicate_autostart,
            hypr.existing_autostart(),
            self._save_autostart,
            is_new=False,
        ).present(self)

    def _save_autostart(self, entry: store.Autostart, launch: bool) -> None:
        self.store.upsert_autostart(entry)
        self.apply_changes(f"В автозапуске: {entry.description}")
        if launch:
            self._launch(entry)

    def _launch(self, entry: store.Autostart) -> None:
        ok, out = hypr.launch_now(entry.command)
        self.toast(f"Запускаю {entry.description}" if ok else f"Не вышло запустить: {out}")

    def _on_launch_now(self, _button, entry_id: str) -> None:
        entry = self.store.find_autostart(entry_id)
        if entry:
            self._launch(entry)

    def _on_autostart_delete(self, _button, entry_id: str) -> None:
        entry = self.store.find_autostart(entry_id)
        if not entry:
            return
        dialog = Adw.AlertDialog(
            heading="Убрать из автозапуска?",
            body=(
                f"{entry.description}\n\nСама программа останется установленной — "
                "перестанет только запускаться сама при входе."
            ),
        )
        dialog.add_response("cancel", "Отмена")
        dialog.add_response("delete", "Убрать")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", self._on_autostart_delete_response, entry_id)
        dialog.present(self)

    def _on_autostart_delete_response(self, _dialog, response: str, entry_id: str) -> None:
        if response != "delete":
            return
        entry = self.store.remove_autostart(entry_id)
        if entry:
            self.apply_changes(f"Убрано из автозапуска: {entry.description}")

    def _on_autostart_toggle(self, _switch, state: bool, entry_id: str) -> bool:
        if self._busy:
            return False
        entry = self.store.find_autostart(entry_id)
        if not entry or entry.enabled == state:
            return False
        entry.enabled = state
        self.apply_changes("Автозапуск включён" if state else "Автозапуск выключен")
        return False

    # --- страница «занятые клавиши» --------------------------------------

    def _build_system_page(self) -> Gtk.Widget:
        self._system_search = Gtk.SearchEntry(placeholder_text="Поиск по клавише или команде…")
        self._system_search.connect(
            "search-changed", lambda _e: self._system_list.invalidate_filter()
        )

        self._system_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._system_list.add_css_class("boxed-list")
        self._system_list.set_filter_func(self._system_filter)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(12)
        box.set_margin_bottom(18)
        box.set_margin_start(18)
        box.set_margin_end(18)
        box.append(self._system_search)
        box.append(self._system_list)

        clamp = Adw.Clamp(maximum_size=760)
        clamp.set_child(box)
        scroller = Gtk.ScrolledWindow(vexpand=True)
        scroller.set_child(clamp)

        empty = Adw.StatusPage(
            icon_name="dialog-information-symbolic",
            title="Hyprland не отвечает",
            description="Список активных биндов доступен только внутри сессии Hyprland.",
        )
        self._system_stack = _stack_with_empty(scroller, empty)
        return self._system_stack

    def _system_filter(self, row) -> bool:
        query = self._system_search.get_text().casefold().strip()
        return not query or query in getattr(row, "_search", "")

    def refresh_system(self) -> None:
        child = self._system_list.get_first_child()
        while child is not None:
            self._system_list.remove(child)
            child = self._system_list.get_first_child()

        binds = hypr.active_binds()
        self._system_stack.set_visible_child_name("list" if binds else "empty")
        if not binds:
            return

        mine = {(b.modmask, b.key.casefold()) for b in self.store.binds if b.enabled}
        for item in sorted(
            binds, key=lambda b: (str(b.get("key", "")).casefold(), int(b.get("modmask", 0)))
        ):
            key = str(item.get("key", "")) or f"code:{item.get('keycode')}"
            mask = int(item.get("modmask", 0))
            names = [store.MOD_LABELS.get(n, n) for n in mask_to_names(mask)]
            dispatcher = str(item.get("dispatcher", ""))
            arg = str(item.get("arg", ""))

            if dispatcher == "__lua":
                subtitle = "задано в lua-конфиге"
            else:
                subtitle = f"{dispatcher} {arg}".strip()

            row = Adw.ActionRow(subtitle=esc(subtitle))
            row.add_prefix(keycap_box(names + [key]))
            if (mask, key.casefold()) in mine:
                tag = Gtk.Label(label="HyprBind", valign=Gtk.Align.CENTER)
                tag.add_css_class("accent")
                tag.add_css_class("caption-heading")
                row.add_suffix(tag)
            row._search = f"{' '.join(names)} {key} {subtitle}".casefold()
            self._system_list.append(row)

    # --- страница «резервные копии» --------------------------------------

    def _build_backups_page(self) -> Gtk.Widget:
        self._backups_group = Adw.PreferencesGroup(
            title="Резервные копии",
            description=(
                "Полный снимок ~/.config/hypr снимается автоматически перед каждым "
                "изменением. Восстановление тоже создаёт копию, так что откат можно отменить."
            ),
        )
        page = Adw.PreferencesPage()
        page.add(self._backups_group)

        empty = Adw.StatusPage(
            icon_name="document-revert-symbolic",
            title="Копий пока нет",
            description="Первая появится при первом сохранении бинда.",
        )
        self._backups_stack = _stack_with_empty(page, empty)
        return self._backups_stack

    def refresh_backups(self) -> None:
        for row in self._backup_rows:
            self._backups_group.remove(row)
        self._backup_rows = []

        snapshots = backup.list_all()
        for snap in snapshots:
            reason = BACKUP_REASONS.get(snap.reason, snap.reason or "изменение")
            note = "только конфиги" if snap.partial else f"{snap.file_count} файлов"
            row = Adw.ActionRow(title=esc(snap.human_time), subtitle=esc(f"{reason} · {note}"))
            row.add_prefix(Gtk.Image.new_from_icon_name("document-revert-symbolic"))
            button = Gtk.Button(label="Восстановить", valign=Gtk.Align.CENTER)
            button.connect("clicked", self._on_restore, snap)
            row.add_suffix(button)
            self._backups_group.add(row)
            self._backup_rows.append(row)

        self._backups_stack.set_visible_child_name("list" if snapshots else "empty")

    def _on_restore(self, _button, snap) -> None:
        dialog = Adw.AlertDialog(
            heading="Восстановить конфиг?",
            body=(
                f"Файлы из копии от {snap.human_time} будут записаны поверх текущих "
                "в ~/.config/hypr, после чего Hyprland перезагрузится.\n\n"
                "Перед этим снимется копия текущего состояния — откат можно будет отменить."
            ),
        )
        dialog.add_response("cancel", "Отмена")
        dialog.add_response("restore", "Восстановить")
        dialog.set_response_appearance("restore", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", self._on_restore_response, snap)
        dialog.present(self)

    def _on_restore_response(self, _dialog, response: str, snap) -> None:
        if response != "restore":
            return
        safety = hypr.restore_snapshot(snap)
        self.store = store.Store().load()
        self.refresh_mine()
        self.refresh_autostart()
        self.refresh_backups()
        self.refresh_status()
        self.toast(f"Восстановлено. Прежнее состояние сохранено как {safety.human_time}")

    # --- операции с биндами ----------------------------------------------

    def _occupied_map(self) -> dict[tuple[int, str], str]:
        """Сочетания, занятые не нами — для предупреждений в диалоге."""
        mine = {(b.modmask, b.key.casefold()) for b in self.store.binds}
        result: dict[tuple[int, str], str] = {}
        for item in hypr.active_binds():
            key = str(item.get("key", ""))
            if not key:
                continue
            ident = (int(item.get("modmask", 0)), key.casefold())
            if ident in mine:
                continue
            dispatcher = str(item.get("dispatcher", ""))
            arg = str(item.get("arg", ""))
            result[ident] = (
                "задано в lua-конфиге" if dispatcher == "__lua" else f"{dispatcher} {arg}".strip()
            )
        return result

    def add_current(self) -> None:
        """Кнопка «Добавить» добавляет то, что уместно на открытой странице."""
        if self._stack.get_visible_child_name() == "autostart":
            self.add_autostart()
        else:
            self.add_bind()

    def add_bind(self) -> None:
        BindDialog(
            store.Bind(),
            self._occupied_map(),
            self.store.internal_conflict,
            self._save_bind,
            is_new=True,
        ).present(self)

    def _on_edit(self, _button, bind_id: str) -> None:
        bind = self.store.find(bind_id)
        if not bind:
            return
        BindDialog(
            bind,
            self._occupied_map(),
            self.store.internal_conflict,
            self._save_bind,
            is_new=False,
        ).present(self)

    def _save_bind(self, bind: store.Bind) -> None:
        self.store.upsert(bind)
        self.apply_changes(f"Сохранено: {bind.pretty_combo}")

    def _on_delete(self, _button, bind_id: str) -> None:
        bind = self.store.find(bind_id)
        if not bind:
            return
        dialog = Adw.AlertDialog(
            heading="Удалить бинд?",
            body=f"{bind.pretty_combo} — {bind.description}",
        )
        dialog.add_response("cancel", "Отмена")
        dialog.add_response("delete", "Удалить")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", self._on_delete_response, bind_id)
        dialog.present(self)

    def _on_delete_response(self, _dialog, response: str, bind_id: str) -> None:
        if response != "delete":
            return
        bind = self.store.remove(bind_id)
        if bind:
            self.apply_changes(f"Удалено: {bind.pretty_combo}")

    def _on_toggle(self, _switch: Gtk.Switch, state: bool, bind_id: str) -> bool:
        if self._busy:
            return False
        bind = self.store.find(bind_id)
        if not bind or bind.enabled == state:
            return False
        bind.enabled = state
        self.apply_changes("Бинд включён" if state else "Бинд выключен")
        return False

    # --- применение и статус ---------------------------------------------

    def apply_changes(self, message: str) -> None:
        self._busy = True
        try:
            result = hypr.apply(self.store, "save")
        except hypr.ApplyError as exc:
            self.store = store.Store().load()
            self.refresh_mine()
            self.refresh_autostart()
            self.refresh_backups()
            self.refresh_status()
            error_dialog(
                self,
                "Изменение не применено",
                f"{exc}\n\nКонфиг автоматически возвращён к рабочему состоянию, "
                "Hyprland перезагружен со старыми настройками.",
                exc.detail,
            )
            return
        finally:
            self._busy = False

        self.refresh_mine()
        self.refresh_autostart()
        self.refresh_backups()
        self.refresh_status()
        self.toast(result.warning or message, timeout=8 if result.warning else 4)

    def refresh_status(self) -> None:
        if not hypr.include_installed():
            if self.store.binds:
                self._banner.set_title("HyprBind не подключён к hyprland.lua — бинды не работают")
                self._banner_detail = (
                    "Блок подключения отсутствует в главном конфиге. Он добавится "
                    "автоматически при следующем сохранении бинда."
                )
                self._banner.set_revealed(True)
            else:
                self._banner.set_revealed(False)
            return

        errors = hypr.config_errors()
        if errors:
            self._banner.set_title("Hyprland сообщает об ошибках в конфиге")
            self._banner_detail = errors
            self._banner.set_revealed(True)
        else:
            self._banner.set_revealed(False)

    def _on_banner_clicked(self, *_a) -> None:
        error_dialog(self, "Подробности", "", self._banner_detail or "—")

    def _on_page_changed(self, *_a) -> None:
        name = self._stack.get_visible_child_name()
        if name == "system":
            self.refresh_system()
        elif name == "backups":
            self.refresh_backups()
        elif name == "autostart":
            self.refresh_autostart()

    def toast(self, message: str, timeout: int = 4) -> None:
        self._toasts.add_toast(Adw.Toast(title=message, timeout=timeout))
