"""
文件存储抽象层。
- 当前实现：本地磁盘（manga_outputs/）
- 未来可换：S3 / OSS / MinIO，业务代码不动
- 关键功能：
  * 路径安全（防 path traversal）
  * 原子写（tmp + replace）
  * 用户隔离前缀（PR2 接入用户系统后用）
"""
from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import Protocol

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger("core.storage")

# 允许的图片后缀
ALLOWED_IMAGE_SUFFIXES: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp"})


class StorageBackend(Protocol):
    """存储后端接口。本地/S3 都实现这个协议。"""

    @property
    def root(self) -> Path: ...

    def resolve(self, rel_path: str) -> Path: ...

    def write_bytes(self, rel_path: str, data: bytes) -> None: ...

    def read_bytes(self, rel_path: str) -> bytes: ...

    def exists(self, rel_path: str) -> bool: ...

    def delete(self, rel_path: str) -> bool: ...

    def delete_tree(self, rel_path: str) -> bool: ...

    def list_files(self, rel_dir: str, suffixes: frozenset[str] | None = None) -> list[str]: ...


class LocalStorage:
    """本地磁盘后端。所有路径相对 storage_local_root。"""

    def __init__(self, root: Path):
        self._root = root.resolve()
        self._root.mkdir(parents=True, exist_ok=True)

    @property
    def root(self) -> Path:
        return self._root

    def resolve(self, rel_path: str) -> Path:
        """把相对路径解析为绝对路径，并防 path traversal。"""
        rel = Path(rel_path)
        if rel.is_absolute() or any(part in ("", ".", "..") for part in rel.parts):
            raise ValueError(f"Invalid relative path: {rel_path!r}")
        target = (self._root / rel).resolve()
        try:
            target.relative_to(self._root)
        except ValueError as exc:
            raise ValueError(f"Path escapes storage root: {rel_path!r}") from exc
        return target

    def write_bytes(self, rel_path: str, data: bytes) -> None:
        """原子写入：tmp + atomic replace，防半文件。"""
        target = self.resolve(rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + f".{uuid.uuid4().hex}.tmp")
        try:
            tmp.write_bytes(data)
            tmp.replace(target)
        except OSError:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    logger.debug("清理临时文件失败", exc_info=True)
                    pass
            raise

    def read_bytes(self, rel_path: str) -> bytes:
        return self.resolve(rel_path).read_bytes()

    def exists(self, rel_path: str) -> bool:
        try:
            return self.resolve(rel_path).exists()
        except ValueError:
            return False

    def delete(self, rel_path: str) -> bool:
        try:
            target = self.resolve(rel_path)
        except ValueError:
            return False
        if not target.exists() or not target.is_file():
            return False
        try:
            target.unlink()
            return True
        except OSError as exc:
            logger.warning("delete failed: %s (%s)", target, exc)
            return False

    def delete_tree(self, rel_path: str) -> bool:
        try:
            target = self.resolve(rel_path)
        except ValueError:
            return False
        if not target.exists() or not target.is_dir():
            return False
        try:
            shutil.rmtree(target)
            return True
        except OSError as exc:
            logger.warning("delete_tree failed: %s (%s)", target, exc)
            return False

    def list_files(
        self, rel_dir: str, suffixes: frozenset[str] | None = None
    ) -> list[str]:
        try:
            target = self.resolve(rel_dir)
        except ValueError:
            return []
        if not target.exists() or not target.is_dir():
            return []
        result: list[str] = []
        for p in sorted(target.iterdir()):
            if not p.is_file():
                continue
            if suffixes and p.suffix.lower() not in suffixes:
                continue
            result.append(str(p.relative_to(self._root)))
        return result


def _build_storage() -> StorageBackend:
    if settings.storage_backend == "local":
        return LocalStorage(settings.storage_local_root)
    # 未来 S3 实现接在这里
    raise NotImplementedError(f"Storage backend not implemented: {settings.storage_backend}")


# 单例
storage: StorageBackend = _build_storage()
