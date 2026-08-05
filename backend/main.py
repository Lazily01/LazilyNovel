"""
向后兼容入口：旧 main.py 仍可被 start.command 调用，但实际跑的是 app.main。
PR1 之后建议直接用 `python -m app.main` 或 `uvicorn app.main:app`。
"""
from app.main import app  # noqa: F401  re-export FastAPI app

if __name__ == "__main__":
    import os
    import uvicorn

    reload_enabled = os.getenv("RELOAD", "true").lower() == "true"
    # 只监控 app/ 代码目录：logs/ 等文件写入会触发 watchfiles 误判，
    # 导致 reload 死循环重启（每次写日志 → 重启 → 再写日志…），
    # 并会杀死执行中的长任务（图谱同步/报告生成）。
    uvicorn.run(
        "app.main:app",
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "8000")),
        reload=reload_enabled,
        reload_dirs=["app"] if reload_enabled else None,
    )
