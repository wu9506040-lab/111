# 智造计划智能体平台 · 跨机 Docker 一键部署指南

本压缩包/仓库为**完整可独立运行项目**，已包含：
- 全部后端源码（`backend/`，FastAPI + LightGBM + OR-Tools CP-SAT + 受控 AI Agent Harness + 多方案/白盒/通知/沙箱引擎）
- 全部前端源码（`frontend/`，React 18 + TypeScript + Vite + Recharts，收敛后的 5 页主线 + 设置中心 + 顶栏通知铃铛 + 经营推演分支 + 多周期下拉图）
- 完整演示数据集（`数据/` 01~07 标准制造 Excel）
- 干净仓库源码与环境模板（已剔除本地 `.env`、`var/.local_secret` 与历史 `var/exports/*`，首次启动时自动初始化 85 张表、导入演示数据集并生成目标环境独立密钥；生产模式默认禁用 `/auth/switch` 免密切换）
- 完整架构、产品与演示文档（`docs/FULL_SYSTEM_DESIGN.md`、`docs/ARCHITECTURE.md`、`docs/PRD.md`、`docs/PRODUCT_DEMO_PLAYBOOK.md`、`docs/EXTERNAL_KB_INTEGRATION_CONTRACT.md`）
- Docker 镜像构建文件与三种编排方案（`Dockerfile`、`docker-compose.yml`、`docker-compose.sqlite.yml`、`docker-compose.prod.yml`）

---

## 一、目标电脑前置条件

只需安装 **Docker Desktop**（Windows / macOS）或 **Docker Engine + Docker Compose v2**（Linux），**无需在本机安装 Python、Node.js 或 PostgreSQL**。

---

## 二、一键启动方式（推荐：PostgreSQL 16 完整生产架构）

1. 将项目解压或克隆到目标电脑任意英文路径（例如 `D:\smart-mfg-platform`）。
2. **Windows 用户**：直接双击运行 `start-docker.bat`（或在终端执行）：
   ```powershell
   Copy-Item .env.example .env
   docker compose up -d --build
   ```
3. **macOS / Linux 用户**：
   ```bash
   chmod +x start-docker.sh
   ./start-docker.sh
   ```
4. 等待构建启动完成，浏览器访问：**http://localhost:8000**

> **数据初始化与自动迁移说明**：首次启动空库时，系统自动初始化 **85 张表**并导入 `数据/` 下的标准制造数据集；若挂载目录中已有历史 `./var/platform.db`，启动 PostgreSQL 时会自动无损迁移数据与自增序列进 PostgreSQL 16。如需一键补齐 52 周年度季节演示历史，可运行：
> ```bash
> docker compose exec platform python backend/scripts/backfill_yearly_history.py --force
> ```

---

## 三、可选启动模式

### 1. 轻量单容器模式（直接用 SQLite，无需拉取 PostgreSQL 镜像）
```bash
docker compose -f docker-compose.sqlite.yml up -d --build
```
访问地址同样为 **http://localhost:8000**，直接读写 `./var/platform.db`。

### 2. 严格生产鉴权模式（上线交付用）
修改 `.env` 中的 `PG_PASSWORD` 与 `PLATFORM_SECRET_KEY`（至少 32 位随机字符），然后执行：
```bash
docker compose -f docker-compose.prod.yml up -d --build
```
该模式下强制启用 401 登录鉴权（默认账号密码见下方，上线后请及时修改）。

---

## 四、默认账号与大模型配置

- **内置 4 个岗位演示账号**（默认密码均为 `123456`）：
  - `admin`（张厂长 · 管理层 — 全部页面与审批权限）
  - `planner`（陈雪 · 需求计划员）
  - `scheduler`（王磊 · 排程主管）
  - `data_mgr`（李敏 · 数据管理员）
- **配置大模型（可选）**：
  - 方式 1：在 `.env` 中填入 `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL` 后执行 `docker compose up -d`；
  - 方式 2：启动后在页面进入 **「设置与数据中心 → AI 模型与外部集成」** 可视化填写并测试连通（内置 SSRF 守卫；不配置 API Key 时，系统自动使用本地确定性推理引擎，全功能可用）。

---

## 五、常用运维命令

```bash
# 查看实时日志
docker compose logs -f platform

# 重启服务
docker compose restart

# 停止并移除容器（保留数据库数据卷）
docker compose down

# 在线备份数据库
docker compose exec platform python backend/scripts/backup_db.py
```
