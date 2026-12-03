# S-T01-T01 构建与部署骨架 —— 统一命令入口
# 权威源：T01技术方案与任务拆解 第一部分 §6 / 第三部分 A1-A3；架构与编码约定 §3.6 / §3.7.6
# M1 纪律：install/build 只离线校验预装包，不执行 pip install、不联网。

PY ?= python
DC = docker compose -f deploy/docker-compose.yml
CORE_PKGS = fastapi pydantic sqlalchemy pytest mypy ruff
PG_USER ?= postgres
PG_DB ?= smart_forecast

.PHONY: help deps install build test lint typecheck contract golden dev migrate config clean

help:
	@echo "可用目标："
	@echo "  deps       A1 取证：grep 校验 6 项核心依赖的 pyproject.toml 行首声明"
	@echo "  install    离线校验预装包并输出缺失清单（不联网、不装包）"
	@echo "  build      A2 离线构建：依赖 install，全程无在线装包尝试"
	@echo "  test       pytest 全量测试"
	@echo "  lint       ruff 静态检查（E/F/ANN/B/SIM/ARG）"
	@echo "  typecheck  mypy strict 类型检查"
	@echo "  contract   29 项常绿契约测试（backend/tests/contracts）"
	@echo "  golden     冻结协议 golden test（误差必须为 0）"
	@echo "  dev        拉起 PG16（docker compose up -d）"
	@echo "  migrate    空库按 001 -> 002 -> 005 顺序执行 migration"
	@echo "  config     A3 取证：docker compose config 语法校验"
	@echo "  clean      清理 Python 缓存"

deps:
	@grep -E '^(fastapi|pydantic|sqlalchemy|pytest|mypy|ruff)[ ]*=' pyproject.toml

install:
	@missing=""; \
	for p in $(CORE_PKGS); do \
	  if ! $(PY) -c "import $$p" 2>/dev/null; then \
	    missing="$$missing $$p"; \
	  else \
	    $(PY) -c "import importlib.metadata as m; print('  $$p == ' + m.version('$$p'))"; \
	  fi; \
	done; \
	if [ -n "$$missing" ]; then \
	  echo "缺失预装包:$$missing"; \
	  echo "联网 pip 索引不通，不执行在线装包；请补齐离线环境。"; \
	  exit 1; \
	fi; \
	echo "离线依赖校验通过: $(CORE_PKGS)（未联网）"

build: install
	@echo "离线构建完成（A2：未联网、未执行 pip install）"

test:
	$(PY) -m pytest backend/tests -q

lint:
	$(PY) -m ruff check backend

typecheck:
	$(PY) -m mypy backend/app

contract:
	$(PY) -m pytest backend/tests/contracts -q

golden:
	$(PY) -m pytest backend/tests -q -m golden

dev:
	$(DC) up -d

migrate:
	@for f in 001_ods.sql 002_fact_demand.sql 005_asof_views_rls.sql; do \
	  echo "apply $$f"; \
	  $(DC) exec -T pg psql -U $(PG_USER) -d $(PG_DB) -f - < backend/db/migrations/$$f || exit 1; \
	done

config:
	$(DC) config

clean:
	$(PY) -m ruff clean 2>/dev/null || true
	find backend -type d -name __pycache__ -prune -exec rm -rf {} +
