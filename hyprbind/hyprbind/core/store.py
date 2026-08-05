"""Модель бинда, хранилище (binds.json) и генерация конфига Hyprland.

Источник правды — binds.json. Файл конфига Hyprland из него ГЕНЕРИРУЕТСЯ
целиком при каждом сохранении, поэтому его никогда не нужно разбирать
обратно. Это убирает целый класс ошибок «сломали конфиг кривым парсером».
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import backup, paths

# Модификаторы в том порядке, в котором их показываем и записываем.
MODIFIERS = ("SUPER", "CTRL", "ALT", "SHIFT")

MOD_LABELS = {"SUPER": "Super", "CTRL": "Ctrl", "ALT": "Alt", "SHIFT": "Shift"}

# Битовые маски Hyprland — ими же оперирует `hyprctl binds -j`.
MOD_MASKS = {"SHIFT": 1, "CAPS": 2, "CTRL": 4, "ALT": 8, "SUPER": 64}

# Поддерживаемые действия: id -> (человеческое имя, lua-выражение, conf-диспетчер)
ACTIONS = {
    "exec": ("Запустить приложение или команду", None, "exec"),
    "killactive": ("Закрыть активное окно", "hl.dsp.window.close()", "killactive"),
    "fullscreen": (
        "Полноэкранный режим",
        'hl.dsp.window.fullscreen({ mode = "fullscreen", action = "toggle" })',
        "fullscreen",
    ),
    "float": (
        "Плавающее окно (вкл/выкл)",
        'hl.dsp.window.float({ action = "toggle" })',
        "togglefloating",
    ),
    "pseudo": ("Псевдо-тайлинг", "hl.dsp.window.pseudo()", "pseudo"),
}

HEADER_LUA = """\
-- ЭТОТ ФАЙЛ СГЕНЕРИРОВАН ПРОГРАММОЙ HyprBind.
-- Любые правки будут перезаписаны при следующем сохранении из GUI.
-- Источник правды: {source}
-- Резервные копии: {backups}
"""

HEADER_CONF = """\
# ЭТОТ ФАЙЛ СГЕНЕРИРОВАН ПРОГРАММОЙ HyprBind.
# Любые правки будут перезаписаны при следующем сохранении из GUI.
# Источник правды: {source}
# Резервные копии: {backups}
"""


class BindError(ValueError):
    """Бинд не проходит проверку — показываем текст пользователю как есть."""


@dataclass
class Bind:
    key: str = ""
    mods: list[str] = field(default_factory=list)
    action: str = "exec"
    command: str = ""
    app_name: str = ""
    app_id: str = ""
    icon: str = ""
    enabled: bool = True
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    # --- представление -------------------------------------------------

    @property
    def combo(self) -> str:
        """Как показываем пользователю и как пишем в lua: SUPER + SHIFT + Q."""
        return " + ".join([*self.ordered_mods, self.key])

    @property
    def ordered_mods(self) -> list[str]:
        return [m for m in MODIFIERS if m in self.mods]

    @property
    def pretty_combo(self) -> str:
        return " + ".join([MOD_LABELS.get(m, m) for m in self.ordered_mods] + [self.key])

    @property
    def modmask(self) -> int:
        return sum(MOD_MASKS.get(m, 0) for m in self.mods)

    @property
    def description(self) -> str:
        if self.action == "exec":
            return self.app_name or self.command
        return ACTIONS[self.action][0]

    @property
    def detail(self) -> str:
        if self.action == "exec":
            return self.command
        return ACTIONS[self.action][0]

    # --- проверка ------------------------------------------------------

    def validate(self) -> None:
        if not self.key.strip():
            raise BindError("Не выбрана клавиша.")
        if any(ch.isspace() for ch in self.key):
            raise BindError("В названии клавиши не должно быть пробелов.")
        if self.action not in ACTIONS:
            raise BindError(f"Неизвестное действие: {self.action}")
        if self.action == "exec" and not self.command.strip():
            raise BindError("Не указана команда для запуска.")
        for mod in self.mods:
            if mod not in MODIFIERS:
                raise BindError(f"Неизвестный модификатор: {mod}")

    # --- сериализация --------------------------------------------------

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "key": self.key,
            "mods": self.ordered_mods,
            "action": self.action,
            "command": self.command,
            "app_name": self.app_name,
            "app_id": self.app_id,
            "icon": self.icon,
            "enabled": self.enabled,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Bind":
        return cls(
            id=str(data.get("id") or uuid.uuid4().hex[:12]),
            key=str(data.get("key", "")),
            mods=[m for m in data.get("mods", []) if m in MODIFIERS],
            action=str(data.get("action", "exec")),
            command=str(data.get("command", "")),
            app_name=str(data.get("app_name", "")),
            app_id=str(data.get("app_id", "")),
            icon=str(data.get("icon", "")),
            enabled=bool(data.get("enabled", True)),
        )

    def copy(self) -> "Bind":
        return replace(self, mods=list(self.mods))


MAX_DELAY = 300


@dataclass
class Autostart:
    """Программа, запускаемая при входе в сессию Hyprland."""

    command: str = ""
    app_name: str = ""
    app_id: str = ""
    icon: str = ""
    delay: int = 0
    enabled: bool = True
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    @property
    def description(self) -> str:
        return self.app_name or self.command

    @property
    def detail(self) -> str:
        if self.delay:
            return f"через {self.delay} с · {self.command}"
        return self.command

    @property
    def effective_command(self) -> str:
        """Задержка делается обычным sleep — hl.exec_cmd выполняет строку в шелле."""
        if self.delay > 0:
            return f"sleep {self.delay} && {self.command}"
        return self.command

    def validate(self) -> None:
        if not self.command.strip():
            raise BindError("Не указана команда для автозапуска.")
        if not 0 <= self.delay <= MAX_DELAY:
            raise BindError(f"Задержка должна быть от 0 до {MAX_DELAY} секунд.")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "command": self.command,
            "app_name": self.app_name,
            "app_id": self.app_id,
            "icon": self.icon,
            "delay": self.delay,
            "enabled": self.enabled,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Autostart":
        try:
            delay = int(data.get("delay", 0))
        except (TypeError, ValueError):
            delay = 0
        return cls(
            id=str(data.get("id") or uuid.uuid4().hex[:12]),
            command=str(data.get("command", "")),
            app_name=str(data.get("app_name", "")),
            app_id=str(data.get("app_id", "")),
            icon=str(data.get("icon", "")),
            delay=max(0, min(MAX_DELAY, delay)),
            enabled=bool(data.get("enabled", True)),
        )

    def copy(self) -> "Autostart":
        return replace(self)


def normalize_key(name: str) -> str:
    """Привести имя клавиши к виду, который понимает Hyprland.

    Одиночные буквы — в верхний регистр (как в дефолтном конфиге), остальные
    keysym-имена (Return, space, F5, XF86AudioPlay) оставляем как есть.
    """
    name = name.strip()
    if len(name) == 1 and name.isalpha():
        return name.upper()
    return name


def lua_string(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


# --- генерация конфига --------------------------------------------------


def render_lua(binds: list[Bind], autostart: list[Autostart] | None = None) -> str:
    lines = [
        HEADER_LUA.format(source=paths.binds_json(), backups=paths.backups_dir()),
        "",
    ]
    active = [b for b in binds if b.enabled]
    if not active:
        lines.append("-- Пока нет ни одного включённого бинда.")
    for bind in active:
        if bind.action == "exec":
            dispatcher = f"hl.dsp.exec_cmd({lua_string(bind.command)})"
        else:
            dispatcher = ACTIONS[bind.action][1]
        comment = bind.description.replace("\n", " ")
        lines.append(f"-- {comment}")
        lines.append(f"hl.bind({lua_string(bind.combo)}, {dispatcher})")

    running = [a for a in (autostart or []) if a.enabled]
    if running:
        # hl.on даёт отдельную подписку на каждый вызов, поэтому обработчики
        # из hyprland.lua продолжают работать — этот просто добавляется к ним.
        lines.append("")
        lines.append("-- Автозапуск при входе в сессию")
        lines.append('hl.on("hyprland.start", function()')
        for item in running:
            comment = item.description.replace("\n", " ")
            lines.append(f"\t-- {comment}")
            lines.append(f"\thl.exec_cmd({lua_string(item.effective_command)})")
        lines.append("end)")
    lines.append("")
    return "\n".join(lines)


def render_conf(binds: list[Bind], autostart: list[Autostart] | None = None) -> str:
    lines = [
        HEADER_CONF.format(source=paths.binds_json(), backups=paths.backups_dir()),
        "",
    ]
    for bind in binds:
        if not bind.enabled:
            continue
        mods = " ".join(bind.ordered_mods)
        dispatcher = ACTIONS[bind.action][2]
        comment = bind.description.replace("\n", " ")
        lines.append(f"# {comment}")
        if bind.action == "exec":
            lines.append(f"bind = {mods}, {bind.key}, {dispatcher}, {bind.command}")
        else:
            lines.append(f"bind = {mods}, {bind.key}, {dispatcher}")

    for item in autostart or []:
        if not item.enabled:
            continue
        lines.append(f"# {item.description}")
        lines.append(f"exec-once = {item.effective_command}")
    lines.append("")
    return "\n".join(lines)


def render(binds: list[Bind], autostart: list[Autostart] | None = None) -> str:
    if paths.is_lua_config():
        return render_lua(binds, autostart)
    return render_conf(binds, autostart)


# --- хранилище ----------------------------------------------------------


class Store:
    """Список биндов + чтение/запись binds.json."""

    def __init__(self) -> None:
        self.binds: list[Bind] = []
        self.autostart: list[Autostart] = []

    def load(self) -> "Store":
        path = paths.binds_json()
        self.binds = []
        self.autostart = []
        if not path.is_file():
            return self
        try:
            data = json.loads(path.read_text("utf-8"))
        except (ValueError, OSError) as exc:
            backup.log(f"binds.json не читается ({exc}); начинаем с пустого списка")
            return self
        for item in data.get("binds", []):
            try:
                self.binds.append(Bind.from_dict(item))
            except (TypeError, ValueError) as exc:
                backup.log(f"пропущен повреждённый бинд {item!r}: {exc}")
        # Файлы версии 1 просто не содержат ключа autostart.
        for item in data.get("autostart", []):
            try:
                self.autostart.append(Autostart.from_dict(item))
            except (TypeError, ValueError) as exc:
                backup.log(f"пропущена повреждённая запись автозапуска {item!r}: {exc}")
        return self

    def to_json(self) -> str:
        payload = {
            "version": 2,
            "binds": [b.to_dict() for b in self.binds],
            "autostart": [a.to_dict() for a in self.autostart],
        }
        return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"

    def render(self) -> str:
        return render(self.binds, self.autostart)

    def save_json(self) -> None:
        backup.write_atomic(paths.binds_json(), self.to_json())

    # --- операции над списком -----------------------------------------

    def find(self, bind_id: str) -> Bind | None:
        return next((b for b in self.binds if b.id == bind_id), None)

    def upsert(self, bind: Bind) -> None:
        bind.validate()
        for index, existing in enumerate(self.binds):
            if existing.id == bind.id:
                self.binds[index] = bind
                return
        self.binds.append(bind)

    def remove(self, bind_id: str) -> Bind | None:
        bind = self.find(bind_id)
        if bind:
            self.binds.remove(bind)
        return bind

    def find_autostart(self, entry_id: str) -> Autostart | None:
        return next((a for a in self.autostart if a.id == entry_id), None)

    def upsert_autostart(self, entry: Autostart) -> None:
        entry.validate()
        for index, existing in enumerate(self.autostart):
            if existing.id == entry.id:
                self.autostart[index] = entry
                return
        self.autostart.append(entry)

    def remove_autostart(self, entry_id: str) -> Autostart | None:
        entry = self.find_autostart(entry_id)
        if entry:
            self.autostart.remove(entry)
        return entry

    def duplicate_autostart(self, entry: Autostart) -> Autostart | None:
        """Такая же команда уже в списке — чтобы не запускать программу дважды."""
        for other in self.autostart:
            if other.id != entry.id and other.command.strip() == entry.command.strip():
                return other
        return None

    def internal_conflict(self, bind: Bind) -> Bind | None:
        """Другой бинд HyprBind на то же сочетание."""
        for other in self.binds:
            if other.id == bind.id or not other.enabled:
                continue
            if other.modmask == bind.modmask and other.key.casefold() == bind.key.casefold():
                return other
        return None


def snapshot_paths() -> list[Path]:
    """Файлы, которые HyprBind считает своими (для показа в UI)."""
    return [paths.binds_json(), paths.generated_config(), paths.main_config()]
