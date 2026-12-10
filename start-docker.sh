#!/usr/bin/env bash
set -euo pipefail

echo "=========================================================="
echo "  智造计划智能体平台 · Docker 一键启动（含 PostgreSQL 16）"
echo "=========================================================="

if ! command -v docker >/dev/null 2>&1; then
  echo "[错误] 未检测到 docker，请先安装并启动 Docker。"
  exit 1
fi

if [ ! -f ".env" ]; then
  cp .env.example .env
  echo "[提示] 已从 .env.example 自动生成 .env 配置文件"
fi

docker compose up -d --build
docker compose ps

echo ""
echo "启动完成！浏览器访问：http://localhost:${APP_PORT:-8000}"
echo "默认演示账号：admin / planner / scheduler / data_mgr（密码 123456）"
echo "查看日志：docker compose logs -f platform"
echo "停止服务：docker compose down"
