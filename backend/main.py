"""
向后兼容入口：旧 main.py 仍可被 start.command 调用，但实际跑的是 app.main。
PR1 之后建议直接用 `python -m app.main` 或 `uvicorn app.main:app`。
"""
from app.main import app  # noqa: F401  re-export FastAPI app

if __name__ == "__main__":
    import uvicorn

    from app.core.config import settings

    # 热重载开关单一来源是 settings.reload（env RELOAD，prod 由配置校验强制关）。
    # 只监控 app/ 与 analysis_engine/src/ 代码目录：logs/、var/、data/ 等文件写入会触发
    # watchfiles 误判，导致 reload 死循环重启，并会杀死执行中的长任务（图谱同步/报告生成）。
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.reload,
        reload_dirs=["app", "analysis_engine/src"] if settings.reload else None,
    )
