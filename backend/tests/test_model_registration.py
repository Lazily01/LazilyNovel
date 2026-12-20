"""模型注册契约：Chapter 的关系必须能被解析（防止清理「漫画死代码」时连带打断全库）。

背景（2026-09-22 实测踩到）：`shared/models/chapter.py` 里
`images = relationship("MangaImage", order_by="MangaImage.image_number")` 用的是
**字符串 forward reference**，注释写着「运行时无需 import」。实际上 SQLAlchemy 在
**第一次配置 mapper 时**要把这个名字解析出来 —— 名字不在注册表里，任何 Chapter
查询都会抛 InvalidRequestError。

那天我在删「实验室三件套」对应的后端死代码，顺手清掉了引用 app.models.manga 的
那一处（manga 路由），自己写的验证脚本随即在 `query(Story)` 上炸了：
`expression 'MangaImage.image_number' failed to locate a name`。
服务本身没坏，只因为 routers/import_export.py 仍在 import 它 —— **靠一次巧合撑着**。

所以这里钉两条契约：
1. 聚合入口 app/models 必须注册 MangaImage（封面/导入导出都在用它的表）；
2. 只 import 聚合入口后，Chapter 的 mapper 能配起来（关系名字可解析）。
如果哪天有人再把 MangaImage 当死代码删掉，这个测试会先红。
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


def test_aggregation_entry_registers_manga_image():
    """MangaImage 必须留在 app.models 的聚合注册里（它是封面的落地表）。"""
    import app.models as models

    assert "MangaImage" in models.__all__, "MangaImage 不在 app.models 聚合入口 —— 封面/导入导出会断"
    assert hasattr(models, "MangaImage")
    assert "manga_images" in models.Base.metadata.tables, "manga_images 表未注册进 metadata"
    assert "chapters" in models.Base.metadata.tables


def test_chapter_mapper_resolves_images_relationship():
    """只 import 聚合入口 → Chapter.images 的字符串关系名必须解析得出来。"""
    from sqlalchemy import inspect as sa_inspect

    import app.models  # noqa: F401  聚合注册（脚本/迁移也应先 import 它）
    from shared.models.chapter import Chapter

    mapper = sa_inspect(Chapter)
    rel_names = {r.key for r in mapper.relationships}
    assert "images" in rel_names
    # 触发关系解析：未注册 MangaImage 时这里会抛
    # InvalidRequestError: expression 'MangaImage.image_number' failed to locate a name
    assert mapper.relationships["images"].mapper.class_.__name__ == "MangaImage"
