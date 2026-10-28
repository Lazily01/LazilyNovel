#!/usr/bin/env python
"""数据库自动备份脚本：pg_dump 自定义格式（-Fc）+ 滚动保留最近 N 份。

推荐 crontab 用法（每日凌晨 3 点备份，保留 7 份，日志追加到 var/backups/backup.log）：

    0 3 * * * cd /path/to/LazilyNovel/backend && ./.venv/bin/python scripts/backup_db.py --keep 7 >> var/backups/backup.log 2>&1

行为说明：
- 连接串读环境变量 DATABASE_URL（--url 可覆盖）；为空时回退解析 backend/.env 里的 DATABASE_URL。
- 支持 postgresql:// 与 postgresql+asyncpg://（+driver 会被剥掉，pg_dump 只认 postgresql://）。
- dump 输出到 backend/var/backups/db-YYYYmmdd-HHMMSS.dump（自定义格式，用 pg_restore 恢复）。
- 本机没有 pg_dump 时，自动回退用 `docker exec <postgres 容器> pg_dump`（也可用
  --docker <容器名> / 环境变量 PG_CONTAINER 显式指定容器）。
- 保留最近 N 份（--keep，默认 7），超出删除最旧。
- 任一步失败：stderr 输出明确错误并 exit 1。
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

BACKUP_DIR = Path(__file__).resolve().parent.parent / "var" / "backups"
BACKUP_PREFIX = "db-"
DUMP_SUFFIX = ".dump"

# pg_dump 对 +asyncpg/+psycopg2 这类方言后缀不认识，统一剥掉
_DRIVER_SUFFIXES = ("+asyncpg", "+psycopg2", "+psycopg")


def normalize_database_url(url: str) -> str:
    """postgresql+asyncpg://... → postgresql://...；非 postgres scheme 报错。"""
    url = (url or "").strip()
    for suffix in _DRIVER_SUFFIXES:
        if url.startswith(f"postgresql{suffix}://"):
            return "postgresql://" + url[len(f"postgresql{suffix}://"):]
    if url.startswith("postgres://"):  # 老式 scheme，pg_dump 也认，但统一成 postgresql
        return "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        return url
    raise ValueError(f"仅支持 PostgreSQL 连接串（postgresql:// 或 postgresql+asyncpg://）， got: {url[:60]}")


def parse_database_url(url: str) -> dict[str, str | int | None]:
    """连接串拆成 pg_dump 参数组件。"""
    normalized = normalize_database_url(url)
    parts = urlsplit(normalized)
    if not parts.path or parts.path == "/":
        raise ValueError("DATABASE_URL 缺少库名（路径部分）")
    return {
        "host": parts.hostname or "localhost",
        "port": parts.port or 5432,
        "user": unquote(parts.username) if parts.username else None,
        "password": unquote(parts.password) if parts.password else None,
        "dbname": parts.path.lstrip("/").split("?")[0],
    }


def build_pg_dump_args(target: dict[str, str | int | None]) -> list[str]:
    """拼 pg_dump 参数（-Fc 自定义格式）。可执行文件由 resolve_pg_tool 提供。"""
    args = ["-Fc"]
    if target.get("host"):
        args += ["-h", str(target["host"])]
    if target.get("port"):
        args += ["-p", str(target["port"])]
    if target.get("user"):
        args += ["-U", str(target["user"])]
    args += ["-d", str(target["dbname"])]
    return args


def resolve_pg_tool(tool: str, docker_container: str | None) -> tuple[list[str], str | None]:
    """定位 pg_dump / pg_restore：优先本机 PATH，找不到则回退 docker exec。

    返回 (命令前缀, PGPASSWORD 需要通过 docker exec -e 传入时的说明)；前缀形如
    ["pg_dump"] 或 ["docker", "exec", "-e", "PGPASSWORD=xxx", "容器", "pg_dump"]。
    找不到时抛 RuntimeError。
    """
    found = shutil.which(tool)
    if found:
        return [found], None
    container = docker_container or os.environ.get("PG_CONTAINER")
    if not container and shutil.which("docker"):
        # 自动发现：找一个正在运行的 postgres 容器（多容器时要求显式指定）
        try:
            out = subprocess.run(
                ["docker", "ps", "--format", "{{.Names}} {{.Image}}"],
                capture_output=True, text=True, timeout=15, check=True,
            ).stdout.splitlines()
        except (subprocess.SubprocessError, OSError):
            out = []
        candidates = [line.split()[0] for line in out if "postgres" in line.lower()]
        if len(candidates) == 1:
            container = candidates[0]
            print(f"[backup_db] 本机无 {tool}，自动使用 docker 容器 {container}", file=sys.stderr)
        elif len(candidates) > 1:
            raise RuntimeError(
                f"本机无 {tool}，且发现多个 postgres 容器 {candidates}，"
                f"请用 --docker <容器名> 显式指定"
            )
    if container:
        # PGPASSWORD 需要在容器内生效：由调用方把 env 注入 docker exec -e
        return ["docker", "exec", container, tool], container
    raise RuntimeError(
        f"找不到 {tool}：请安装 PostgreSQL 客户端，或用 --docker <容器名> / 环境变量 "
        f"PG_CONTAINER 指定运行着 Postgres 的 docker 容器"
    )


def _wrap_env(prefix: list[str], password: str | None) -> list[str]:
    """docker exec 模式把 PGPASSWORD 以 -e 注入容器内环境。"""
    if prefix[:1] == ["docker"] and password:
        return prefix[:2] + ["-e", f"PGPASSWORD={password}"] + prefix[2:]
    return prefix


def dump_database(
    url: str,
    out_path: Path,
    *,
    docker_container: str | None = None,
) -> Path:
    """执行 pg_dump 生成自定义格式 dump，失败抛 RuntimeError。"""
    target = parse_database_url(url)
    prefix, _ = resolve_pg_tool("pg_dump", docker_container)
    cmd = _wrap_env(prefix, str(target["password"] or "")) + build_pg_dump_args(target)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    if prefix[:1] != ["docker"] and target.get("password"):
        env["PGPASSWORD"] = str(target["password"])
    with out_path.open("wb") as fh:
        proc = subprocess.run(cmd, stdout=fh, stderr=subprocess.PIPE, env=env)
    if proc.returncode != 0:
        out_path.unlink(missing_ok=True)
        raise RuntimeError(
            f"pg_dump 失败（exit {proc.returncode}）: {proc.stderr.decode(errors='replace').strip()}"
        )
    if not out_path.exists() or out_path.stat().st_size == 0:
        out_path.unlink(missing_ok=True)
        raise RuntimeError("pg_dump 未产生有效输出（dump 为空）")
    return out_path


def verify_dump(dump_path: Path, *, docker_container: str | None = None) -> bool:
    """用 pg_restore --list 校验 dump 归档有效；无法校验时返回 False（不视为失败）。"""
    try:
        prefix, _ = resolve_pg_tool("pg_restore", docker_container)
    except RuntimeError as exc:
        print(f"[backup_db] 跳过 dump 校验（{exc}）", file=sys.stderr)
        return False
    # pg_restore 从 stdin 读 dump；docker exec 必须带 -i 才会转发 stdin。
    cmd = ["docker", "exec", "-i", *prefix[2:], "-l"] if prefix[:1] == ["docker"] else [*prefix, "-l"]
    with dump_path.open("rb") as fh:
        proc = subprocess.run(cmd, stdin=fh, capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError(
            f"dump 校验失败（pg_restore -l exit {proc.returncode}）: "
            f"{proc.stderr.decode(errors='replace').strip()}"
        )
    return True


def prune_old_backups(backup_dir: Path, keep: int) -> list[Path]:
    """保留最近 keep 份 db-*.dump，返回被删除的文件列表。"""
    dumps = sorted(
        backup_dir.glob(f"{BACKUP_PREFIX}*{DUMP_SUFFIX}"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    removed = []
    for old in dumps[keep:]:
        old.unlink(missing_ok=True)
        removed.append(old)
    return removed


def _load_url_from_env_file(env_file: Path) -> str | None:
    """从 backend/.env 读 DATABASE_URL（环境变量未设置时的回退）。"""
    if not env_file.exists():
        return None
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("DATABASE_URL="):
            return line.split("=", 1)[1].strip().strip("'\"") or None
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PostgreSQL 数据库备份（pg_dump -Fc + 滚动保留）")
    parser.add_argument("--url", help="数据库连接串；默认读 DATABASE_URL 环境变量，再回退 backend/.env")
    parser.add_argument("--keep", type=int, default=7, help="保留最近几份 dump（默认 7）")
    parser.add_argument("--docker", dest="docker_container", help="运行 pg_dump 的 docker 容器名（本机无 pg_dump 时）")
    parser.add_argument("--out-dir", type=Path, default=BACKUP_DIR, help="dump 输出目录")
    parser.add_argument("--no-verify", action="store_true", help="跳过 pg_restore --list 校验")
    args = parser.parse_args(argv)

    url = args.url or os.environ.get("DATABASE_URL") or _load_url_from_env_file(
        Path(__file__).resolve().parent.parent / ".env"
    )
    if not url:
        print("[backup_db] 错误：未找到 DATABASE_URL（环境变量 / --url / backend/.env 均为空）", file=sys.stderr)
        return 1
    if args.keep < 1:
        print("[backup_db] 错误：--keep 必须 >= 1", file=sys.stderr)
        return 1

    try:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        out_path = args.out_dir / f"{BACKUP_PREFIX}{stamp}{DUMP_SUFFIX}"
        dump_database(url, out_path, docker_container=args.docker_container)
        print(f"[backup_db] dump 完成: {out_path} ({out_path.stat().st_size} bytes)")
        if not args.no_verify:
            if verify_dump(out_path, docker_container=args.docker_container):
                print("[backup_db] dump 校验通过（pg_restore --list）")
        removed = prune_old_backups(args.out_dir, args.keep)
        for f in removed:
            print(f"[backup_db] 清理旧备份: {f.name}")
        return 0
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"[backup_db] 错误：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
