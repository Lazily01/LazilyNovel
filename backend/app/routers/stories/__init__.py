"""故事路由（原 app/routers/stories.py 按业务域拆分）。

import 顺序即路由注册顺序，**不可随意调整**：FastAPI 按声明顺序匹配，
`/extract-style`、`/import-novel` 等静态路径必须先于 `/{story_id}` 参数
路由 import，否则会被参数路由吞掉（405/404）。

对外保持原导入路径：from app.routers.stories import router
"""
from __future__ import annotations

from app.routers.stories._router import router  # noqa: F401  (对外导出名，保持原 import 契约)
from app.routers.stories import style, import_novel, interview, crud, blueprint, chapter_v2, characters  # noqa: F401  按序注册
