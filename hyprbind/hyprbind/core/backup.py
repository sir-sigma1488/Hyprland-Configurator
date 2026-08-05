"""Резервные копии конфига Hyprland.

Принцип: перед КАЖДОЙ записью в конфиг делается полный снимок каталога
~/.config/hypr. Каталог маленький (сотни килобайт), поэтому снимок целиком —
самый надёжный вариант. Если каталог вдруг разросся, снимок автоматически
сужается до конфигурационных файлов.

Восстановление само по себе тоже создаёт снимок, так что откат можно откатить.
"""

from __future__ import annotations

import json
import shutil
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import paths

# Каталоги, которые никогда не попадают в снимок.
EXCLUDED_DIRS = {".git", "backups", "__pycache__"}

# Если каталог конфига больше этого размера — копируем только конфиги.
FULL_SNAPSHOT_LIMIT = 64 * 1024 * 1024

CONFIG_SUFFIXES = {".lua", ".conf", ".json", ".sh", ".toml", ".ini", ".css"}

# Сколько снимков храним.
KEEP_SNAPSHOTS = 40


@dataclass(frozen=True)
class Snapshot:
    path: Path
    stamp: datetime
    reason: str
    partial: bool
    file_count: int

    @property
    def human_time(self) -> str:
        return self.stamp.strftime("%d.%m.%Y %H:%M:%S")

    def file(self, relative: Path | str) -> Path:
        return self.path / "tree" / relative


def _tree_size(root: Path) -> int:
    total = 0
    for item in root.rglob("*"):
        if any(part in EXCLUDED_DIRS for part in item.relative_to(root).parts):
            continue
        if item.is_file() and not item.is_symlink():
            total += item.stat().st_size
    return total


def _iter_sources(root: Path, partial: bool):
    for item in root.rglob("*"):
        rel = item.relative_to(root)
        if any(part in EXCLUDED_DIRS for part in rel.parts):
            continue
        if not item.is_file() or item.is_symlink():
            continue
        if partial and item.suffix not in CONFIG_SUFFIXES:
            continue
        yield item, rel


def create(reason: str) -> Snapshot:
    """Снять полную копию каталога конфига. Возвращает описание снимка."""
    root = paths.hypr_dir()
    root.mkdir(parents=True, exist_ok=True)
    paths.backups_dir().mkdir(parents=True, exist_ok=True)

    partial = _tree_size(root) > FULL_SNAPSHOT_LIMIT
    stamp = datetime.now()
    safe_reason = "".join(c if c.isalnum() or c in "-_" else "-" for c in reason)[:40]
    base = paths.backups_dir() / f"{stamp:%Y%m%d-%H%M%S}__{safe_reason}"

    # Крайне маловероятная коллизия по секунде — просто добавляем суффикс.
    target = base
    n = 1
    while target.exists():
        n += 1
        target = Path(f"{base}-{n}")

    tree = target / "tree"
    count = 0
    for src, rel in _iter_sources(root, partial):
        dst = tree / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        count += 1

    meta = {
        "created": stamp.isoformat(timespec="seconds"),
        "reason": reason,
        "partial": partial,
        "file_count": count,
        "source": str(root),
    }
    (target / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), "utf-8")

    prune()
    return Snapshot(target, stamp, reason, partial, count)


def _load(path: Path) -> Snapshot | None:
    meta_path = path / "meta.json"
    if not (path / "tree").is_dir():
        return None
    reason, partial, count = "", False, 0
    stamp = datetime.fromtimestamp(path.stat().st_mtime)
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text("utf-8"))
            stamp = datetime.fromisoformat(meta.get("created", stamp.isoformat()))
            reason = meta.get("reason", "")
            partial = bool(meta.get("partial", False))
            count = int(meta.get("file_count", 0))
        except (ValueError, OSError):
            pass
    return Snapshot(path, stamp, reason, partial, count)


def list_all() -> list[Snapshot]:
    """Снимки от свежих к старым."""
    root = paths.backups_dir()
    if not root.is_dir():
        return []
    found = [s for s in (_load(p) for p in root.iterdir() if p.is_dir()) if s]
    return sorted(found, key=lambda s: s.stamp, reverse=True)


def prune(keep: int = KEEP_SNAPSHOTS) -> int:
    """Удалить старые снимки сверх лимита. Возвращает число удалённых."""
    snaps = list_all()
    removed = 0
    for snap in snaps[keep:]:
        try:
            shutil.rmtree(snap.path)
            removed += 1
        except OSError:
            pass
    return removed


def restore(snapshot: Snapshot) -> Snapshot:
    """Вернуть файлы из снимка поверх текущего конфига.

    Перед восстановлением снимается копия текущего состояния — она и
    возвращается, чтобы откат можно было отменить.
    """
    safety = create("pre-restore")
    root = paths.hypr_dir()
    tree = snapshot.path / "tree"
    for src in tree.rglob("*"):
        if not src.is_file():
            continue
        dst = root / src.relative_to(tree)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    # Файлы, которыми владеет HyprBind, удаляем, если в снимке их не было:
    # иначе откат «до установки» оставил бы за собой сгенерированные биндами.
    for managed in (paths.generated_config(), paths.binds_json()):
        if managed.exists() and not (tree / managed.relative_to(root)).exists():
            managed.unlink()

    return safety


def write_atomic(path: Path, text: str) -> None:
    """Запись через временный файл + fsync + rename: файл никогда не бывает обрезанным."""
    import os

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.hyprbind-tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    dir_fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def log(message: str) -> None:
    """Журнал действий — чтобы после отката было видно, что происходило."""
    try:
        paths.state_dir().mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(paths.log_file(), "a", encoding="utf-8") as fh:
            fh.write(f"[{stamp}] {message}\n")
    except OSError:
        pass
