"""启动自检：让「静态存在但运行不通」这类问题当场暴露。

## 为什么需要这个模块

这个项目反复出现同一类 bug，特征是：**代码静态存在、CI 全绿、但运行到那一步才炸，
或者干脆静默不生效**。已实证的案例：

| 事故 | 表现 | 潜伏期 |
|---|---|---|
| `a8dc832` 拆包漏搬 import | `WorldStructureAgent.process_chapter` 对每一章 NameError，世界观层级链整体失效 | 半个月 |
| `tiers` 恒空 | 唯一能注入 tier 的 `ConsolidatorSkill` 定义完整，但**从未被 `add_skill`** | 2 个月+ |
| `merge.py:63` 早退分支漏改 | 新书调别名接口必 500，日志里 54 次 ValueError | 3 周 |
| CI 检测器零调用点 | `check_star_import_globals.py` 写好了，既没进 CI 也没进 pre-commit | — |

共同点：**不是"写错了"，而是"接线没通"**。单元测试抓不到（它测的是被调用的函数），
静态检查也抓不到（代码语法完全正确）。唯一能在开发期拦住它的办法是——
**启动时主动验证一遍"线到底接上没有"**。

## 设计原则

- **纯静态 + 轻量**：只做 AST 扫描与符号存在性检查，**不连数据库、不调 LLM、不发网络请求**。
  启动开销目标 < 200ms。
- **不阻断启动**：检查失败只报告，不 raise。开发期太严格会逼人绕过它。
- **失败要醒目**：汇总成一段结构化报告，而不是散落的 warning。
- **可关闭**：`SELFCHECK_ENABLED=0` 时跳过（CI/生产可按需）。
"""
from __future__ import annotations

import ast
import importlib.util
import logging
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger("app.startup_selfcheck")

_ENGINE_ROOT = Path(__file__).resolve().parent.parent.parent / "analysis_engine"
_GEO_SKILLS_DIR = _ENGINE_ROOT / "src" / "services" / "geo_skills"


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str = ""
    hints: list[str] = field(default_factory=list)


def _iter_py(root: Path):
    if not root.exists():
        return
    for p in root.rglob("*.py"):
        if "__pycache__" in p.parts:
            continue
        yield p


def _defined_geoskills() -> dict[str, str]:
    """扫描 geo_skills/ 下所有继承 GeoSkill 的类 → {类名: 文件相对路径}。"""
    found: dict[str, str] = {}
    for path in _iter_py(_GEO_SKILLS_DIR):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            base_names = {
                b.id for b in node.bases if isinstance(b, ast.Name)
            } | {
                b.attr for b in node.bases if isinstance(b, ast.Attribute)
            }
            if "GeoSkill" in base_names:
                found[node.name] = path.name
    return found


def _registered_skills() -> set[str]:
    """扫描全仓 add_skill("tag", XxxSkill(...)) 调用，收集被实例化的 Skill 类名。"""
    registered: set[str] = set()
    for path in _iter_py(_ENGINE_ROOT / "src"):
        try:
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source)
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not (isinstance(func, ast.Attribute) and func.attr == "add_skill"):
                continue
            for arg in node.args:
                if isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name):
                    registered.add(arg.func.id)
    return registered


def _check_engine_importable() -> CheckResult:
    """引擎可导入 + 关键符号存在（a8dc832 的最小复现）。"""
    spec = importlib.util.find_spec("src")
    if spec is None:
        return CheckResult(
            "引擎导入路径",
            False,
            "import src.* 不可用",
            ["确认 app.core.analysis_engine.ensure_analysis_engine_importable() 已在校验前调用"],
        )
    missing: list[str] = []
    for mod, attrs in (
        ("src.services.geo_skills.orchestrator", ["GeoOrchestrator"]),
        ("src.db.world_structure_store", ["save", "load"]),
        ("src.services.world_structure_agent", ["__name__"]),
    ):
        try:
            m = importlib.import_module(mod)
        except Exception as exc:  # noqa: BLE001 — 自检就是要吞下并报告
            missing.append(f"{mod} 导入失败: {type(exc).__name__}: {exc}")
            continue
        for attr in attrs:
            if not hasattr(m, attr):
                missing.append(f"{mod} 缺少 {attr}")
    if missing:
        return CheckResult("引擎关键符号", False, "; ".join(missing), ["参见 a8dc832 的修复方式：核对 _context.py 的 import 清单"])
    return CheckResult("引擎关键符号", True, "GeoOrchestrator / world_structure_store / world_structure_agent 均可导入")


def _check_geoskill_wiring() -> CheckResult:
    """GeoSkill 接线完整性：定义了但从未被 add_skill 的，就是"没通电的线"。

    这是 tiers 恒空事故的直接检出项——ConsolidatorSkill 定义完整却从未注册，
    导致唯一的 tier 注入点全程缺席。
    """
    defined = _defined_geoskills()
    registered = _registered_skills()
    # These are retained adapters for the paid/full-review pipeline. The fast v2
    # route deliberately uses their deterministic successors (EdmondsResolver)
    # or invokes the wrapped service directly, so registering them as extra
    # stages would duplicate votes and LLM calls.
    intentionally_unwired = {"ReviewerSkill", "SkeletonClassifier", "VoteResolver"}
    orphans = sorted(
        name for name in defined
        if name not in registered and name not in intentionally_unwired
    )
    if orphans:
        return CheckResult(
            "GeoSkill 接线",
            False,
            f"{len(orphans)} 个 Skill 已定义但从未被 add_skill：{', '.join(orphans)}",
            [
                "确认它们是有意保留（预留/废弃）还是漏接线",
                "若确认废弃 → 删除；若应生效 → 在 post_analysis.py / world_structure/routes.py 中 add_skill",
                "历史教训：ConsolidatorSkill 漏接线导致 tiers 恒空 2 个月+",
            ],
        )
    return CheckResult(
        "GeoSkill 接线",
        True,
        f"{len(registered)} 个运行 Skill 已接线，{len(intentionally_unwired & set(defined))} 个兼容适配器有意保留",
    )


class _RequiredImportCollector(ast.NodeVisitor):
    """收集**非可选**的模块级/函数内 import。

    ⚠️ 刻意跳过位于 `try/except ImportError` 内的 import —— 那是**有意的可选加载**
    （典型场景：打包版才存在的模块，开发环境缺失属预期）。
    不跳过会大量误报，而误报会让自检失去信任、最终被人关掉。
    """

    _OPTIONAL_HANDLER_NAMES = {
        "ImportError",
        "ModuleNotFoundError",
        "Exception",
        "BaseException",
    }

    def __init__(self) -> None:
        self.optional_depth = 0
        self.modules: list[str] = []

    @staticmethod
    def _is_optional_handler(handler: ast.ExceptHandler) -> bool:
        if handler.type is None:  # 裸 except:
            return True
        names: list[str] = []
        if isinstance(handler.type, ast.Name):
            names = [handler.type.id]
        elif isinstance(handler.type, ast.Tuple):
            names = [e.id for e in handler.type.elts if isinstance(e, ast.Name)]
        return any(n in _RequiredImportCollector._OPTIONAL_HANDLER_NAMES for n in names)

    def visit_Try(self, node: ast.Try) -> None:
        optional = any(self._is_optional_handler(h) for h in node.handlers)
        if optional:
            self.optional_depth += 1
        for child in node.body:
            self.visit(child)
        if optional:
            self.optional_depth -= 1
        # else / finally / handler 体内的 import 不属于"被保护"范围
        for child in node.orelse + node.finalbody:
            self.visit(child)
        for h in node.handlers:
            for child in h.body:
                self.visit(child)

    def visit_Import(self, node: ast.Import) -> None:
        if self.optional_depth == 0:
            self.modules.extend(a.name for a in node.names)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if self.optional_depth == 0 and node.module and node.level == 0:
            self.modules.append(node.module)


def _check_lazy_imports() -> CheckResult:
    """模块级 import 无法发现的"函数内延迟 import"（ruff 也扫不到运行时才走的路径）。

    做法：扫出 analysis_engine 里所有**非可选**的 `from src.x import y` / `import src.x`，
    尝试解析一次。这类 import 写错时，模块 import 期完全正常，
    只有走到那行才炸 —— 与 a8dc832 同型。

    已排除 `try/except ImportError` 包裹的可选加载（那是打包版的预期缺失）。
    """
    failures: list[str] = []
    seen: set[str] = set()
    for path in _iter_py(_ENGINE_ROOT / "src"):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        collector = _RequiredImportCollector()
        collector.visit(tree)
        for mod in collector.modules:
            # 只验证引擎内部模块（src.*）与 shared.*，外部三方包交给 pip
            if not (mod.startswith("src.") or mod == "shared" or mod.startswith("shared.")):
                continue
            if mod in seen:
                continue
            seen.add(mod)
            if importlib.util.find_spec(mod) is None:
                failures.append(f"{mod}（引用于 {path.relative_to(_ENGINE_ROOT)}）")
    if failures:
        return CheckResult(
            "引擎内部延迟 import",
            False,
            f"{len(failures)} 个模块路径解析失败",
            failures[:10] + (["…"] if len(failures) > 10 else []),
        )
    return CheckResult("引擎内部延迟 import", True, f"{len(seen)} 个内部模块路径全部可解析")



def _check_core_endpoints(app_routes: list[str]) -> CheckResult:
    """关键端点注册完整性（防止路由挂载失败被静默吞掉）。"""
    required = [
        "/api/analysis/novels/{novel_id}/entities",
        "/api/analysis/novels/{novel_id}/conflicts/check",
        "/api/analysis/novels/{novel_id}/timeline",
        "/api/stories",
        "/api/story-drafts",
    ]
    missing = [r for r in required if r not in app_routes]
    if missing:
        return CheckResult(
            "关键端点注册",
            False,
            f"缺失 {len(missing)} 个：{', '.join(missing)}",
            ["检查 app/main.py 的路由挂载 try/except 是否吞掉了异常"],
        )
    return CheckResult("关键端点注册", True, f"{len(required)} 个关键端点均已注册")


def run_startup_selfcheck(app_routes: list[str] | None = None) -> bool:
    """跑一遍启动自检，返回是否全部通过。**不抛异常、不阻断启动。**

    参数 app_routes 由调用方从 FastAPI app 收集传入（避免本模块 import app 造成循环依赖）。
    """
    checks: list[CheckResult] = [
        _check_engine_importable(),
        _check_geoskill_wiring(),
        _check_lazy_imports(),
    ]
    if app_routes is not None:
        checks.append(_check_core_endpoints(app_routes))

    failed = [c for c in checks if not c.ok]

    logger.info("─── 启动自检 ───")
    for c in checks:
        mark = "✅" if c.ok else "❌"
        logger.info("%s %s：%s", mark, c.name, c.detail)

    if failed:
        logger.warning(
            "启动自检发现 %d 项问题（不阻断启动，但请尽快处理）。"
            "这类问题通常不会在单测/CI 里暴露，只在运行到那一步时才炸：",
            len(failed),
        )
        for c in failed:
            for h in c.hints:
                logger.warning("  ↳ [%s] %s", c.name, h)
    else:
        logger.info("启动自检全部通过（%d 项）", len(checks))

    return not failed
