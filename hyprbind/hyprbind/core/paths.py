"""Все пути, которыми оперирует HyprBind.

Единственное место, где захардкожены имена файлов. Каталог конфига можно
переопределить переменной окружения HYPRBIND_CONFIG_DIR — это используется
тестами, чтобы никогда не трогать настоящий ~/.config/hypr.
"""

from __future__ import annotations

import os
from pathlib import Path

APP_ID = "dev.sigma.HyprBind"
APP_NAME = "HyprBind"


def hypr_dir() -> Path:
    override = os.environ.get("HYPRBIND_CONFIG_DIR")
    if override:
        return Path(override)
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "hypr"


def main_config() -> Path:
    """Главный конфиг Hyprland. Поддерживаем и .lua, и классический .conf."""
    d = hypr_dir()
    lua = d / "hyprland.lua"
    conf = d / "hyprland.conf"
    if lua.exists():
        return lua
    if conf.exists():
        return conf
    # Ничего нет — по умолчанию считаем, что будет lua (Hyprland >= 0.52).
    return lua


def is_lua_config() -> bool:
    return main_config().suffix == ".lua"


def state_dir() -> Path:
    return hypr_dir() / "hyprbind"


def binds_json() -> Path:
    return state_dir() / "binds.json"


def generated_config() -> Path:
    """Файл, которым HyprBind владеет целиком и переписывает при каждом сохранении."""
    return state_dir() / ("generated.lua" if is_lua_config() else "generated.conf")


def backups_dir() -> Path:
    return state_dir() / "backups"


def log_file() -> Path:
    return state_dir() / "hyprbind.log"
