#!/bin/zsh
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
BACKEND_DIR="$PROJECT_DIR/backend"
FRONTEND_DIR="$PROJECT_DIR/frontend"
BACKEND_PORT=8000
FRONTEND_PORT=5173
BACKEND_LOG="$BACKEND_DIR/logs/backend.log"
FRONTEND_LOG="$FRONTEND_DIR/logs/frontend.log"
mkdir -p "$BACKEND_DIR/logs" "$FRONTEND_DIR/logs"

if [[ -f "$HOME/.zshrc" ]]; then
  source "$HOME/.zshrc" >/dev/null 2>&1 || true
fi

kill_port() {
  local port="$1"
  local pids
  pids="$(lsof -ti tcp:"$port" 2>/dev/null || true)"
  if [[ -z "$pids" ]]; then
    echo "端口 $port 没有旧服务"
    return
  fi

  echo "关闭端口 $port 的旧服务: $pids"
  echo "$pids" | xargs kill 2>/dev/null || true
  sleep 1

  pids="$(lsof -ti tcp:"$port" 2>/dev/null || true)"
  if [[ -n "$pids" ]]; then
    echo "强制关闭端口 $port 的残留服务: $pids"
    echo "$pids" | xargs kill -9 2>/dev/null || true
  fi
}

cleanup() {
  echo ""
  echo "正在关闭本次启动的服务..."
  [[ -n "${BACKEND_PID:-}" ]] && kill "$BACKEND_PID" 2>/dev/null || true
  [[ -n "${FRONTEND_PID:-}" ]] && kill "$FRONTEND_PID" 2>/dev/null || true
}

trap cleanup INT TERM EXIT

echo "项目目录: $PROJECT_DIR"
echo ""
echo "清理旧服务..."
kill_port "$BACKEND_PORT"
kill_port "$FRONTEND_PORT"

echo ""
echo "启动 Neo4j 知识图谱..."
NEO4J_COMPOSE_FILE="$PROJECT_DIR/docker-compose.yml"
if command -v docker >/dev/null 2>&1; then
  if docker compose -f "$NEO4J_COMPOSE_FILE" ps -q neo4j 2>/dev/null | grep -q .; then
    echo "Neo4j 容器已在运行"
  else
    echo "启动 Neo4j 容器..."
    docker compose -f "$NEO4J_COMPOSE_FILE" up -d neo4j
    echo "等待 Neo4j 就绪..."
    for i in {1..30}; do
      # 健康检查使用与 docker-compose 同一份 NEO4J_PASSWORD（默认值见 .env.example）
      if docker compose -f "$NEO4J_COMPOSE_FILE" exec -T neo4j cypher-shell -u neo4j -p "${NEO4J_PASSWORD:-lazilynovel2024}" "RETURN 1" >/dev/null 2>&1; then
        echo "Neo4j 已就绪"
        break
      fi
      sleep 2
    done
  fi
else
  echo "警告：未检测到 Docker，知识图谱功能将不可用"
fi

echo ""
echo "启动后端..."
if [[ ! -x "$BACKEND_DIR/.venv/bin/python" ]]; then
  echo "错误：未找到后端虚拟环境 $BACKEND_DIR/.venv"
  echo "请先执行：cd $BACKEND_DIR && python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt"
  echo "（推荐 Python 3.11+，已知兼容到 3.12）"
  exit 1
fi

cd "$BACKEND_DIR"
# 启动前先跑数据库迁移（与 Docker 入口行为一致，见 backend/Dockerfile）
# 新增表/字段随代码一起生效，避免"新表不存在"的运行时错误
echo "执行数据库迁移 (alembic upgrade head)..."
if ! "$BACKEND_DIR/.venv/bin/python" -m alembic upgrade head; then
  echo "错误：数据库迁移失败，请检查 DATABASE_URL 配置（.env）"
  exit 1
fi

# 直接用 venv 里的 python 绝对路径，不依赖 PATH，避免被 pyenv shim 劫持
"$BACKEND_DIR/.venv/bin/python" main.py > "$BACKEND_LOG" 2>&1 &
BACKEND_PID=$!

echo "后端 PID: $BACKEND_PID"
sleep 3
if ! curl -s --max-time 3 "http://127.0.0.1:$BACKEND_PORT/api/stories" >/dev/null; then
  echo "后端启动失败，日志：$BACKEND_LOG"
  tail -40 "$BACKEND_LOG" || true
  exit 1
fi

echo "后端已启动: http://127.0.0.1:$BACKEND_PORT"

echo ""
echo "启动前端..."
if ! command -v npm >/dev/null 2>&1; then
  echo "错误：未找到 npm，请确认 nvm/Node 环境已加载"
  exit 1
fi

cd "$FRONTEND_DIR"
if [[ ! -d node_modules ]]; then
  echo "未检测到 node_modules，正在安装前端依赖..."
  npm install
fi

npm run dev > "$FRONTEND_LOG" 2>&1 &
FRONTEND_PID=$!

echo "前端 PID: $FRONTEND_PID"
sleep 4
if ! curl -s --max-time 3 "http://127.0.0.1:$FRONTEND_PORT" >/dev/null; then
  echo "前端启动失败，日志：$FRONTEND_LOG"
  tail -40 "$FRONTEND_LOG" || true
  exit 1
fi

echo "前端已启动: http://localhost:$FRONTEND_PORT"

echo ""
echo "启动完成，正在打开浏览器..."
open "http://localhost:$FRONTEND_PORT"

echo ""
echo "服务运行中。按 Control + C 可关闭前后端。"
echo "后端日志: $BACKEND_LOG"
echo "前端日志: $FRONTEND_LOG"

wait
