#!/usr/bin/env python3
"""Тесты ядра HyprBind на ИЗОЛИРОВАННОЙ копии конфига.

Ничего из настоящего ~/.config/hypr не изменяется: копия кладётся во временный
каталог, а HYPRBIND_CONFIG_DIR направляет туда весь код. Hyprland тоже не
трогается — переменная HYPRLAND_INSTANCE_SIGNATURE снимается, поэтому
hyprctl не вызывается ни разу.

Запуск:  python3 tests/run_tests.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

REAL_CONFIG = Path.home() / ".config" / "hypr"

SANDBOX = Path(tempfile.mkdtemp(prefix="hyprbind-test-"))
os.environ["HYPRBIND_CONFIG_DIR"] = str(SANDBOX / "hypr")
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)

from hyprbind.core import backup, hypr, paths, store  # noqa: E402

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASSED.append(name)
        print(f"  \033[32m✓\033[0m {name}")
    else:
        FAILED.append(name)
        print(f"  \033[31m✗\033[0m {name}" + (f"\n      {detail}" if detail else ""))


def section(title: str) -> None:
    print(f"\n\033[1m{title}\033[0m")


def real_fingerprint() -> str:
    """Слепок настоящего конфига — чтобы доказать, что тесты его не трогали."""
    import hashlib

    digest = hashlib.sha256()
    if REAL_CONFIG.is_dir():
        for item in sorted(REAL_CONFIG.rglob("*")):
            if ".git" in item.parts or "backups" in item.parts:
                continue
            if item.is_file() and not item.is_symlink():
                digest.update(str(item.relative_to(REAL_CONFIG)).encode())
                digest.update(item.read_bytes())
    return digest.hexdigest()


REAL_BEFORE = real_fingerprint()


def prepare_sandbox() -> Path:
    """Свежая копия настоящего конфига в песочнице, приведённая к виду «до HyprBind».

    На рабочей машине HyprBind уже подключён, поэтому из копии убираются блок
    подключения и каталог с биндами — иначе тесты проверяли бы не то состояние,
    с которого начинает новый пользователь.
    """
    target = SANDBOX / "hypr"
    if target.exists():
        shutil.rmtree(target)
    if REAL_CONFIG.is_dir():
        shutil.copytree(REAL_CONFIG, target, ignore=shutil.ignore_patterns(".git"))
    else:  # на случай запуска не на этой машине
        target.mkdir(parents=True)
        (target / "hyprland.lua").write_text('hl.bind("SUPER + Q", hl.dsp.exec_cmd("kitty"))\n')

    shutil.rmtree(target / "hyprbind", ignore_errors=True)
    hypr.remove_include()
    return target


LUA_STUB = """
local calls = {}
local handlers = {}
hl = {
  bind = function(combo, disp) calls[#calls+1] = combo .. " => " .. tostring(disp) end,
  exec_cmd = function(cmd) calls[#calls+1] = "AUTOSTART: " .. cmd end,
  -- Каждая подписка отдельная, как в настоящем Hyprland.
  on = function(event, fn)
    handlers[#handlers+1] = { event = event, fn = fn }
    return "EventSubscription(" .. #handlers .. ")"
  end,
  dsp = {
    exec_cmd = function(cmd) return "exec:" .. cmd end,
    window = {
      close = function() return "close" end,
      fullscreen = function() return "fullscreen" end,
      float = function() return "float" end,
      pseudo = function() return "pseudo" end,
    },
  },
}
dofile(os.getenv("HB_TARGET"))
-- Имитируем вход в сессию: дёргаем все подписки на hyprland.start.
for _, h in ipairs(handlers) do
  if h.event == "hyprland.start" then h.fn() end
end
print("ПОДПИСОК: " .. #handlers)
for _, line in ipairs(calls) do print(line) end
"""


def run_generated_in_lua(path: Path) -> tuple[bool, str]:
    """Реально выполнить сгенерированный файл в Lua с заглушкой hl."""
    lua = shutil.which("lua5.4") or shutil.which("lua") or shutil.which("luajit")
    if not lua:
        return True, "(lua не установлен, шаг пропущен)"
    stub = SANDBOX / "stub.lua"
    stub.write_text(LUA_STUB)
    env = {**os.environ, "HB_TARGET": str(path)}
    proc = subprocess.run(
        [lua, str(stub)], capture_output=True, text=True, env=env, check=False, timeout=15
    )
    return proc.returncode == 0, (proc.stdout + proc.stderr).strip()


def make_store(*binds: store.Bind) -> store.Store:
    st = store.Store()
    st.binds = list(binds)
    return st


def main() -> int:
    print(f"Песочница: {SANDBOX}")
    root = prepare_sandbox()
    main_cfg = paths.main_config()
    original = main_cfg.read_text("utf-8")

    section("1. Исходное состояние")
    check("копия конфига создана", main_cfg.is_file(), str(main_cfg))
    check("блок подключения ещё не установлен", not hypr.include_installed())
    check("настоящий конфиг не в песочнице", str(REAL_CONFIG) not in str(paths.hypr_dir()))

    section("2. Первое сохранение биндов")
    st = make_store(
        store.Bind(key="K", mods=["SUPER"], action="exec", command="gtk-launch code.desktop",
                   app_name="Visual Studio Code", app_id="code.desktop", icon="code"),
        store.Bind(key="F1", mods=["SUPER", "SHIFT"], action="exec",
                   command='sh -c "echo \\"привет\\" > /tmp/hb"', app_name="Команда с кавычками"),
        store.Bind(key="W", mods=["SUPER", "ALT"], action="killactive"),
        store.Bind(key="Z", mods=["CTRL"], action="exec", command="disabled-app", enabled=False),
    )
    result = hypr.apply(st, "test-save")
    generated = paths.generated_config()
    check("сгенерированный файл создан", generated.is_file(), str(generated))
    check("блок подключения добавлен", hypr.include_installed())
    check("binds.json записан", paths.binds_json().is_file())
    check("снимок создан", result.snapshot.path.is_dir(), str(result.snapshot.path))
    check("Hyprland не дёргался", result.reloaded is False)

    text = generated.read_text("utf-8")
    check("выключенный бинд не попал в конфиг", "disabled-app" not in text)
    check("включённые бинды на месте", text.count("hl.bind(") == 3, text)

    section("3. Сгенерированный Lua действительно исполняется")
    syntax = hypr.check_syntax(generated)
    check("luac -p без ошибок", syntax == "", syntax)
    ok, output = run_generated_in_lua(generated)
    check("файл выполняется в Lua", ok, output)
    check("SUPER + K => запуск кода", "SUPER + K => exec:gtk-launch code.desktop" in output, output)
    check("SUPER + SHIFT + F1 с кавычками цел", 'SUPER + SHIFT + F1 => exec:sh -c "echo \\"привет\\" > /tmp/hb"' in output, output)
    check("SUPER + ALT + W => close", "SUPER + ALT + W => close" in output, output)

    section("3b. Автозапуск")
    st_auto = make_store(*st.binds)
    st_auto.upsert_autostart(store.Autostart(
        command="gtk-launch org.telegram.desktop.desktop", app_name="Telegram"))
    st_auto.upsert_autostart(store.Autostart(command="waybar", app_name="Waybar", delay=3))
    st_auto.upsert_autostart(store.Autostart(command="nope", app_name="Выключено", enabled=False))
    hypr.apply(st_auto, "test-autostart")

    auto_text = generated.read_text("utf-8")
    check("блок автозапуска появился", 'hl.on("hyprland.start"' in auto_text, auto_text)
    check("выключенная запись не попала", '"nope"' not in auto_text)
    check("синтаксис в порядке", hypr.check_syntax(generated) == "", hypr.check_syntax(generated))

    ok, output = run_generated_in_lua(generated)
    check("файл с автозапуском исполняется", ok, output)
    check("подписка ровно одна", "ПОДПИСОК: 1" in output, output)
    check("Telegram стартует",
          "AUTOSTART: gtk-launch org.telegram.desktop.desktop" in output, output)
    check("задержка превращается в sleep", "AUTOSTART: sleep 3 && waybar" in output, output)
    check("выключенное не стартует", "AUTOSTART: nope" not in output, output)
    check("бинды при этом не сломались", "SUPER + K => exec:gtk-launch code.desktop" in output)

    reloaded_auto = store.Store().load()
    check("автозапуск читается обратно из binds.json",
          len(reloaded_auto.autostart) == 3, f"записей: {len(reloaded_auto.autostart)}")
    check("задержка сохранилась",
          any(a.delay == 3 for a in reloaded_auto.autostart))

    check("дубликат команды ловится",
          st_auto.duplicate_autostart(store.Autostart(command="waybar")) is not None)
    check("непохожая команда дубликатом не считается",
          st_auto.duplicate_autostart(store.Autostart(command="waybar-other")) is None)

    for label, bad in (
        ("пустая команда", store.Autostart(command="")),
        ("отрицательная задержка", store.Autostart(command="x", delay=-5)),
        ("слишком большая задержка", store.Autostart(command="x", delay=99999)),
    ):
        try:
            bad.validate()
            check(f"отклоняется автозапуск: {label}", False, "валидация пропустила")
        except store.BindError:
            check(f"отклоняется автозапуск: {label}", True)

    section("3г. «Запустить сейчас» (без Hyprland — прямым запуском)")
    marker = SANDBOX / "launched.txt"
    ok, out = hypr.launch_now(f"touch {marker}")
    for _ in range(30):
        if marker.exists():
            break
        __import__("time").sleep(0.1)
    check("команда действительно выполнилась", marker.exists(), out)
    check("вернулся успех", ok, out)

    section("3в. Файл старого формата (version 1) читается")
    legacy = '{"version": 1, "binds": [{"id": "old1", "key": "P", "mods": ["SUPER"], ' \
             '"action": "exec", "command": "kitty", "enabled": true}]}'
    paths.binds_json().write_text(legacy, "utf-8")
    old = store.Store().load()
    check("бинды из v1 прочитались", len(old.binds) == 1 and old.binds[0].key == "P")
    check("автозапуск пустой, а не падение", old.autostart == [])
    hypr.apply(st_auto, "test-restore-after-legacy")

    section("4. Главный конфиг не пострадал")
    now = main_cfg.read_text("utf-8")
    check("исходный текст полностью сохранён", now.startswith(original.rstrip("\n")), "начало файла изменилось")
    check("пользовательские бинды на месте", 'hl.bind(mainMod .. " + Q"' in now)
    check("блок добавлен ровно один раз", now.count(hypr.BEGIN_LUA) == 1)
    check("блок защищён pcall", "pcall(loadfile" in now and "pcall(chunk)" in now)

    section("5. Повторное сохранение идемпотентно")
    before_snaps = len(backup.list_all())
    hypr.apply(st_auto, "test-save-2")
    now2 = main_cfg.read_text("utf-8")
    check("блок по-прежнему один", now2.count(hypr.BEGIN_LUA) == 1)
    check("главный конфиг не растёт", now2 == now, "файл изменился при повторном применении")
    check("пустое сохранение не плодит копии", len(backup.list_all()) == before_snaps,
          f"копий было {before_snaps}, стало {len(backup.list_all())}")

    st_auto.binds[0].enabled = False
    hypr.apply(st_auto, "test-real-change")
    check("настоящее изменение копию делает", len(backup.list_all()) == before_snaps + 1)
    check("выключённый бинд ушёл из конфига",
          "gtk-launch code.desktop" not in generated.read_text("utf-8"))
    st_auto.binds[0].enabled = True
    hypr.apply(st_auto, "test-restore-change")

    section("5b. Чтение чужого автозапуска из главного конфига")
    foreign = hypr.existing_autostart()
    check("что-то нашлось", bool(foreign), "список пуст")
    check("скрипт из hl.on распознан",
          any("boot_intro.sh" in c for c in foreign), str(foreign))
    check("команда с аргументами распознана",
          any("adguardvpn-cli connect" in c for c in foreign), str(foreign))
    check("переменная помечена как переменная",
          any("переменной" in c for c in foreign), str(foreign))
    check("наш собственный автозапуск сюда не попал",
          not any("waybar" in c for c in foreign), str(foreign))

    section("6. Откат при поломке")
    good_generated = generated.read_text("utf-8")
    good_main = main_cfg.read_text("utf-8")
    original_check = hypr.check_syntax

    hypr.check_syntax = lambda _p: "syntax error: сломано специально"  # type: ignore[assignment]
    broken = make_store(store.Bind(key="B", mods=["SUPER"], action="exec", command="broken"))
    raised = ""
    try:
        hypr.apply(broken, "test-broken")
    except hypr.ApplyError as exc:
        raised = str(exc)
    finally:
        hypr.check_syntax = original_check  # type: ignore[assignment]

    check("применение прервано с ошибкой", bool(raised), raised)
    check("сгенерированный файл откатан", generated.read_text("utf-8") == good_generated)
    check("главный конфиг откатан", main_cfg.read_text("utf-8") == good_main)
    reloaded = store.Store().load()
    check("binds.json откатан", len(reloaded.binds) == 4, f"биндов: {len(reloaded.binds)}")

    section("7. Восстановление из копии")
    snapshots = backup.list_all()
    check("копии перечисляются", len(snapshots) >= 2, f"копий: {len(snapshots)}")
    oldest = snapshots[-1]
    hypr.restore_snapshot(oldest)
    check("вернулись к состоянию до HyprBind", not hypr.include_installed())
    check("сгенерированный файл удалён при откате", not generated.exists())
    check("hyprland.lua побайтово равен исходному", main_cfg.read_text("utf-8") == original)
    check("страховочная копия появилась", len(backup.list_all()) > len(snapshots))

    section("8. Отключение возвращает конфиг в исходный вид")
    st2 = make_store(store.Bind(key="Y", mods=["SUPER"], action="exec", command="kitty"))
    hypr.apply(st2, "test-detach")
    check("подключено", hypr.include_installed())
    hypr.remove_include()
    check("отключено", not hypr.include_installed())
    check("hyprland.lua снова побайтово исходный", main_cfg.read_text("utf-8") == original,
          "остались следы блока")

    section("9. Проверка валидации")
    cases = [
        ("пустая клавиша", store.Bind(key="", mods=["SUPER"], command="x")),
        ("пустая команда", store.Bind(key="K", mods=["SUPER"], action="exec", command="")),
        ("пробел в клавише", store.Bind(key="K L", mods=["SUPER"], action="exec", command="x")),
        ("левый модификатор", store.Bind(key="K", mods=["HYPER"], action="exec", command="x")),
    ]
    for label, bad in cases:
        try:
            bad.validate()
            check(f"отклоняется: {label}", False, "валидация пропустила")
        except store.BindError:
            check(f"отклоняется: {label}", True)

    section("10. Ротация копий")
    for i in range(3):
        backup.create(f"rotate-{i}")
    kept = backup.prune(keep=3)
    check("старые копии удаляются", len(backup.list_all()) == 3, f"осталось {len(backup.list_all())}, удалено {kept}")

    section("11. Настоящий конфиг тестами не тронут")
    check("hyprland.lua не изменился за время тестов",
          real_fingerprint() == REAL_BEFORE,
          "боевой конфиг изменился — это недопустимо")

    print(f"\n\033[1mИтог:\033[0m {len(PASSED)} прошло, {len(FAILED)} упало")
    if FAILED:
        print("\033[31mУпали:\033[0m " + ", ".join(FAILED))
        print(f"Песочница оставлена для разбора: {SANDBOX}")
        return 1
    shutil.rmtree(SANDBOX, ignore_errors=True)
    print("Песочница удалена.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
