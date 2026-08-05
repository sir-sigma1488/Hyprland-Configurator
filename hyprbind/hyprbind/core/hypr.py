"""Взаимодействие с Hyprland и безопасное применение изменений.

Ключевая идея безопасности: HyprBind никогда не редактирует твои бинды в
hyprland.lua. Он владеет отдельным файлом и подключает его к главному конфигу
одним защищённым блоком. Даже если сгенерированный файл окажется битым или
исчезнет, главный конфиг продолжит загружаться — блок обёрнут в pcall.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass

from . import backup, paths, store

BEGIN_LUA = "-- >>> HyprBind: подключение сгенерированных биндов (не редактировать) >>>"
END_LUA = "-- <<< HyprBind <<<"
BEGIN_CONF = "# >>> HyprBind: подключение сгенерированных биндов (не редактировать) >>>"
END_CONF = "# <<< HyprBind <<<"


class ApplyError(RuntimeError):
    """Применение не удалось; конфиг уже возвращён к прежнему состоянию."""

    def __init__(self, message: str, detail: str = "", restored: bool = True) -> None:
        super().__init__(message)
        self.detail = detail
        self.restored = restored


@dataclass
class ApplyResult:
    snapshot: backup.Snapshot
    reloaded: bool
    missing: list[store.Bind]
    warning: str = ""


# --- hyprctl ------------------------------------------------------------


def is_running() -> bool:
    return bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")) and shutil.which("hyprctl")


def _hyprctl(*args: str, timeout: float = 5.0) -> tuple[int, str]:
    if not shutil.which("hyprctl"):
        return 127, "hyprctl не найден"
    try:
        proc = subprocess.run(
            ["hyprctl", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        return 1, str(exc)
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def active_binds() -> list[dict]:
    """Все бинды, которые Hyprland сейчас реально держит."""
    import json

    rc, out = _hyprctl("binds", "-j")
    if rc != 0:
        return []
    try:
        data = json.loads(out)
    except ValueError:
        return []
    return data if isinstance(data, list) else []


def config_errors() -> str:
    rc, out = _hyprctl("configerrors")
    if rc != 0:
        return ""
    text = out.strip()
    if not text or text.lower().startswith("no errors"):
        return ""
    return text


def reload() -> tuple[bool, str]:
    rc, out = _hyprctl("reload", timeout=10.0)
    ok = rc == 0 and "error" not in out.lower()
    return ok, out


def bind_key_set() -> set[tuple[int, str]]:
    return {(int(b.get("modmask", 0)), str(b.get("key", "")).casefold()) for b in active_binds()}


# --- проверка синтаксиса ------------------------------------------------


def check_syntax(path) -> str:
    """Пустая строка = всё хорошо, иначе текст ошибки."""
    if path.suffix != ".lua":
        return ""
    checker = shutil.which("luac") or shutil.which("luac5.4") or shutil.which("luajit")
    if not checker:
        return ""
    args = [checker, "-bl", str(path)] if checker.endswith("luajit") else [checker, "-p", str(path)]
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=10, check=False)
    except (subprocess.SubprocessError, OSError):
        return ""
    if proc.returncode != 0:
        return (proc.stderr or proc.stdout).strip()
    return ""


# --- подключение к главному конфигу -------------------------------------


def include_block() -> str:
    target = paths.generated_config()
    if paths.is_lua_config():
        return "\n".join(
            [
                BEGIN_LUA,
                "do",
                f"\tlocal ok, chunk = pcall(loadfile, {store.lua_string(str(target))})",
                "\tif ok and chunk then pcall(chunk) end",
                "end",
                END_LUA,
            ]
        )
    return "\n".join([BEGIN_CONF, f"source = {target}", END_CONF])


def _markers() -> tuple[str, str]:
    return (BEGIN_LUA, END_LUA) if paths.is_lua_config() else (BEGIN_CONF, END_CONF)


def include_installed() -> bool:
    path = paths.main_config()
    if not path.is_file():
        return False
    begin, _ = _markers()
    return begin in path.read_text("utf-8", errors="replace")


def _strip_block(text: str) -> str:
    begin, end = _markers()
    if begin not in text:
        return text
    head, _, rest = text.partition(begin)
    _, _, tail = rest.partition(end)
    return head.rstrip("\n") + "\n" + tail.lstrip("\n")


def install_include() -> bool:
    """Дописать блок подключения в конец главного конфига. Идемпотентно."""
    path = paths.main_config()
    if not path.is_file():
        raise ApplyError(
            f"Главный конфиг не найден: {path}",
            "HyprBind не создаёт конфиг Hyprland с нуля — сначала настрой его сам.",
            restored=False,
        )
    text = path.read_text("utf-8", errors="replace")
    if include_installed():
        return False
    new_text = text.rstrip("\n") + "\n\n" + include_block() + "\n"
    backup.write_atomic(path, new_text)
    backup.log(f"блок подключения добавлен в {path}")
    return True


def remove_include() -> bool:
    """Убрать блок подключения — полное отключение HyprBind от конфига."""
    path = paths.main_config()
    if not path.is_file() or not include_installed():
        return False
    backup.write_atomic(path, _strip_block(path.read_text("utf-8", errors="replace")))
    backup.log(f"блок подключения удалён из {path}")
    return True


# --- применение ---------------------------------------------------------


def _read(path) -> str | None:
    try:
        return path.read_text("utf-8")
    except OSError:
        return None


def _already_applied(bind_store: store.Store) -> bool:
    """Ничего не изменилось — не трогаем диск и не дёргаем Hyprland зря."""
    return (
        include_installed()
        and _read(paths.generated_config()) == bind_store.render()
        and _read(paths.binds_json()) == bind_store.to_json()
    )


def _null_snapshot() -> backup.Snapshot:
    from datetime import datetime
    from pathlib import Path

    return backup.Snapshot(Path("/dev/null"), datetime.now(), "no-op", False, 0)


def apply(bind_store: store.Store, reason: str = "save") -> ApplyResult:
    """Записать бинды и перезагрузить Hyprland. При любой поломке — откат.

    Порядок: снимок -> запись -> проверка синтаксиса -> подключение ->
    reload -> проверка ошибок конфига. Провал на любом шаге откатывает всё
    к снимку и перезагружает Hyprland обратно.
    """
    for bind in bind_store.binds:
        bind.validate()
    for entry in bind_store.autostart:
        entry.validate()

    if _already_applied(bind_store):
        backup.log("применение пропущено: на диске уже ровно это")
        return ApplyResult(_null_snapshot(), reloaded=False, missing=[])

    snapshot = backup.create(reason)
    backup.log(f"снимок {snapshot.path.name} перед '{reason}'")

    generated = paths.generated_config()
    before = bind_key_set() if is_running() else set()

    def rollback(stage: str, detail: str) -> None:
        backup.log(f"ОТКАТ на шаге '{stage}': {detail}")
        backup.restore(snapshot)
        if is_running():
            reload()

    try:
        backup.write_atomic(generated, bind_store.render())
        bind_store.save_json()
    except OSError as exc:
        rollback("запись", str(exc))
        raise ApplyError("Не удалось записать файл конфига.", str(exc)) from exc

    syntax_error = check_syntax(generated)
    if syntax_error:
        rollback("синтаксис", syntax_error)
        raise ApplyError("Сгенерированный конфиг не прошёл проверку синтаксиса.", syntax_error)

    try:
        install_include()
    except ApplyError:
        raise
    except OSError as exc:
        rollback("подключение", str(exc))
        raise ApplyError("Не удалось подключить файл к hyprland.lua.", str(exc)) from exc

    if not is_running():
        backup.log("Hyprland не запущен — изменения применятся при следующем старте")
        return ApplyResult(snapshot, reloaded=False, missing=[], warning="Hyprland не запущен: изменения вступят в силу при следующем входе в сессию.")

    ok, output = reload()
    if not ok:
        rollback("reload", output)
        raise ApplyError("Hyprland не принял новый конфиг.", output)

    time.sleep(0.4)
    errors = config_errors()
    if errors:
        rollback("configerrors", errors)
        raise ApplyError("Hyprland сообщил об ошибках в конфиге.", errors)

    after = bind_key_set()
    if not after:
        rollback("проверка биндов", "hyprctl binds вернул пустой список")
        raise ApplyError(
            "После перезагрузки Hyprland не осталось ни одного бинда.",
            "Похоже, конфиг перестал загружаться. Всё возвращено обратно.",
        )

    missing = [
        b
        for b in bind_store.binds
        if b.enabled and (b.modmask, b.key.casefold()) not in after
    ]
    warning = ""
    if missing:
        warning = (
            "Hyprland не показывает эти сочетания среди активных — скорее всего, "
            "они уже заняты другим биндом в hyprland.lua: "
            + ", ".join(b.pretty_combo for b in missing)
        )
        backup.log("предупреждение: " + warning)

    backup.log(f"применено успешно, биндов было {len(before)}, стало {len(after)}")
    return ApplyResult(snapshot, reloaded=True, missing=missing, warning=warning)


# --- чужой автозапуск (только чтение) -----------------------------------

_EXEC_CALL = re.compile(r"hl\.exec_cmd\(\s*(.+?)\s*\)\s*$")
_EXEC_ONCE = re.compile(r"^\s*exec-once\s*=\s*(.+?)\s*$")


def _unquote_lua(value: str) -> str:
    """Строковый литерал -> его содержимое; выражение -> пометка о переменной."""
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        body = value[1:-1]
        return body.replace('\\"', '"').replace("\\\\", "\\")
    return f"{value}   (значение из переменной конфига)"


def existing_autostart() -> list[str]:
    """Что уже стартует по твоему hyprland.lua — показываем только для справки.

    Разбор нарочно поверхностный: файл мы не редактируем, поэтому пропущенная
    строчка ничего не ломает, а лишь не попадёт в справочный список.
    """
    path = paths.main_config()
    try:
        text = path.read_text("utf-8", errors="replace")
    except OSError:
        return []

    found: list[str] = []
    if path.suffix != ".lua":
        for line in text.splitlines():
            match = _EXEC_ONCE.match(line)
            if match:
                found.append(match.group(1))
        return found

    inside = False
    for line in text.splitlines():
        stripped = line.strip()
        if not inside:
            if "hl.on(" in stripped and "hyprland.start" in stripped:
                inside = True
            continue
        if stripped.startswith("end)"):
            inside = False
            continue
        match = _EXEC_CALL.search(stripped)
        if match and not stripped.startswith("--"):
            found.append(_unquote_lua(match.group(1)))
    return found


def launch_now(command: str) -> tuple[bool, str]:
    """Запустить команду прямо сейчас, не дожидаясь следующего входа в сессию.

    Через Hyprland — чтобы программа стартовала в том же окружении, что и при
    автозапуске. В lua-конфиге у dispatch свой синтаксис: `hyprctl dispatch exec`
    там разбирается как lua-код и падает, нужна форма hl.dsp.exec_cmd("…").
    Если не вышло — запускаем сами, отдельной сессией процесса.
    """
    if is_running():
        if paths.is_lua_config():
            rc, out = _hyprctl("dispatch", f"hl.dsp.exec_cmd({store.lua_string(command)})")
        else:
            rc, out = _hyprctl("dispatch", "exec", command)
        if rc == 0 and "error" not in out.lower():
            return True, out

    try:
        subprocess.Popen(
            ["sh", "-c", command],
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as exc:
        return False, str(exc)
    return True, "запущено напрямую"


def restore_snapshot(snapshot: backup.Snapshot) -> backup.Snapshot:
    """Откатиться к снимку и перезагрузить Hyprland."""
    safety = backup.restore(snapshot)
    backup.log(f"восстановлен снимок {snapshot.path.name} (страховка: {safety.path.name})")
    if is_running():
        reload()
    return safety
