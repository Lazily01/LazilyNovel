"""路径常量契约：BACKEND_DIR 必须是 backend/，且它派生的目录都在 backend 里面。

背景（2026-09-22 实测）：`shared/config.py` 原先物理在 `app/core/config.py`，按 ADR-0001
下沉一层后 `parents[3]` 静默指向**仓库根**，三处后果全部不报错：
  · storage_local_root → 仓库根的 manga_outputs（空）→ 封面/出图全 404（真实图片在
    backend/manga_outputs，6.6MB），新上传还会写进那个空目录；
  · TASKS_DIR → 仓库根 .tasks → 任务账本按时间劈成两半（backend/.tasks 100 个 /
    仓库根 20 个，互不可见）；
  · env_file → 仓库根 .env（不存在）。
发现路径是「验证封面能取到吗」——一条 404 暴露的。这里把它钉住。
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

for stub_name in ("PIL", "PIL.Image", "sentence_transformers", "graphiti_core"):
    if stub_name not in sys.modules:
        try:
            __import__(stub_name)
        except Exception:
            sys.modules[stub_name] = types.ModuleType("stub")  # type: ignore[arg-type]

from shared.config import BACKEND_DIR, settings  # noqa: E402


def test_backend_dir_is_backend():
    """BACKEND_DIR 必须是 backend/ —— 用「有没有 main.py」证明，而不是靠层级写法。"""
    assert (BACKEND_DIR / "main.py").exists(), f"{BACKEND_DIR} 里没有 main.py，不是 backend/"
    assert BACKEND_DIR.name == "backend"
    # 偏移一级的典型症状：指向仓库根（根下还有一层 backend/）
    assert not (BACKEND_DIR / "backend").exists(), "BACKEND_DIR 指到仓库根了（上溯层级多了一层）"


def test_storage_root_inside_backend():
    """存储根必须在 backend/ 内，且与 main.py 的静态挂载同源（/static/manga → 这个目录）。"""
    root = settings.storage_local_root
    assert root.parent == BACKEND_DIR, f"storage_local_root={root} 不在 {BACKEND_DIR} 下"
    assert root.name == "manga_outputs"


def test_env_file_inside_backend():
    """env_file 必须落在 backend/ 内（backend/.env 才是真实配置文件）。"""
    env_file = Path(str(settings.model_config.get("env_file")))
    assert env_file.parent == BACKEND_DIR, f"env_file={env_file} 不在 {BACKEND_DIR} 下"


def test_tasks_dir_inside_backend():
    """任务账本目录必须在 backend/ 内（否则账本会劈成两半，UI 看不到旧任务）。"""
    from app.services.task_manager import TASKS_DIR

    assert TASKS_DIR.parent == BACKEND_DIR, f"TASKS_DIR={TASKS_DIR} 不在 {BACKEND_DIR} 下"


def test_static_mount_serves_storage_root():
    """静态挂载目录 == 存储根：改一处忘另一处，封面就会 404。"""
    import re

    main_src = (BACKEND_DIR / "app" / "main.py").read_text(encoding="utf-8")
    m = re.search(r'"/static/manga",\s*\n\s*StaticFiles\(directory=str\(([^)]+)\)\)', main_src)
    assert m, "main.py 里没找到 /static/manga 的 StaticFiles 挂载"
    assert m.group(1).strip() == "storage.root", f"静态挂载用了 {m.group(1)}，不是 storage.root"
