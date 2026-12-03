# 可信需求预测平台 · M1 集成说明

M1 交付一条可证伪的窄链路：**真实数据清洗 → 可信预测 → 白盒解释**。三条承重墙纪律贯穿全程：缺货还原只给区间、n<400 强制「证据不足」、解释绑同一 `forecast_run` 且不出净损益排名。

## 目录与页面

| 块 | 页面 | 后端核心 |
|---|---|---|
| 数据治理（清洗） | `frontend/src/pages/DataGovernance.tsx` | `core/profiling/`、`services/cleaning_service.py` |
| 预测工作台 | `frontend/src/pages/ForecastWorkbench.tsx` | `core/routing/`、`services/forecast_orchestrator.py` |
| 模型实验室（解释区） | `frontend/src/pages/ModelLab.tsx` | `core/explanation/`、`services/explanation_service.py` |

通用共享组件：`frontend/src/components/common/`（`EvidenceGradeTag` 复用 T04 解释区唯一实现；`GateBanner` 统一三态结论条）。
API 路由由 `backend/app/main.py` 统一注册；各任务只交付 router，不改集成入口。

## 环境准备

```bash
# 1) PG16（唯一事务源；M1 只启用此容器）
docker compose -f deploy/docker-compose.yml up -d
docker compose -f deploy/docker-compose.yml ps        # 等 sft-pg16 healthy

# 2) 建表（按顺序，命令来自 Makefile migrate）
make migrate        # 001_ods -> 002_fact_demand -> 005_asof_views_rls

# 3) 依赖：离线预装，不执行 pip install / npm install 联网
make install        # 只校验 fastapi/pydantic/sqlalchemy/pytest/mypy/ruff 已预装
cd frontend && npm run build   # node_modules 已预置

# 4) 导入 poC 数据（34 列 CSV，37,471 行）
python backend/scripts/import_demo_csv.py            # 摘要 + SHA-256 取证，不写库
python backend/scripts/import_demo_csv.py --import   # 接入 M1 注册表
```

## 起服务与三块演示

```bash
uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
cd frontend && npm run dev
```

1. **清洗**：数据治理页导入 CSV → 看 12 步 DAG 与批次血缘 → 缺货日显示「原值 0 / 还原区间（估算）」并排，不做真值单点。
2. **预测**：预测工作台选 `as_of`（无默认）→ 跑 `/v1/forecast/runs` → detail 一次拿回画像/分群/路由/点/区间/回测/协调；选少于 400 条的切片可看到「证据不足」与全 None 分位数。
3. **解释**：模型实验室解释区绑定同一个 `forecast_run`，四层解释随 detail 返回；无识别条件的反事实只显示「证据不足 / 情景假设」，不留数字位。

## 全套验证（均可复算）

```bash
python backend/scripts/golden_test.py                  # 固定数据集 + 冻结协议，重跑误差必须为 0
python -m pytest backend/tests/ -q                     # 全量回归（含契约 / 验收 / DB migration）
python -m ruff check backend/scripts/golden_test.py backend/tests/contracts/test_leak_guard.py backend/tests/acceptance/test_m1_e2e.py
python -m mypy --config-file pyproject.toml backend/scripts/golden_test.py
cd frontend && npm run build                           # tsc --noEmit && vite build
```

golden test 首次取证用 `--record` 打印协议 ID 与指纹，回填常量后再跑校验。指纹覆盖点/区间/路由/回测/协调/三态/证据等级；仅排除 `run_id`（uuid4 任务标识，非预测语义）。

## 诚实的边界

- **缺货还原**：观测 0 不是真实需求；还原值只给敏感性区间并标「估算 / 情景假设、不可证伪」，原件锁死不改。
- **证据不足**：`n < 400` → `coverage=None`、分位数全 None、界面显示「不可判定」；不硬给点估计。
- **无 shap 降级**：未装 shap 或无 booster 时 engine 标为等价实现（非 TreeSHAP），绝不冒充；空矩阵返回「证据不足」。
- **解释接线**：T03 `ForecastResult.as_dict()` 不携带 `model_version` / `snapshot_id` / `frozen_at`，在不改 T03 源文件的前提下**无法自动注入** `data["explanation"]`。detail 无 explanation 时前端走诚实占位层，是正确的 fail-closed；不硬凑参数、不伪造冻结信息。
- **ROI / 净损益**：当前阶段不输出 ROI、净损益或净损益排名；人工假设级参数只出 A/B 引导（`ab_guidance`）。
- **数据口径**：`sale_amount` 已归一化，不是绝对销量；`known_at` / 价格成本 / 渠道为模拟，输出恒带 `evidence_grade=模拟`。
- **时间**：`as_of` 必填无默认值；时间与时间戳一律 UTC aware datetime。

## 施工任务与追溯

T01 基础设施 → T02 清洗治理 → T03 预测引擎 → T04 解释门禁 → T05 集成验收。规格见 `SDD规格-T01.md` ~ `SDD规格-T05.md`；验收标准见 `技术架构方案.md` §11；编码红线见 `架构与编码约定.md` §3。
