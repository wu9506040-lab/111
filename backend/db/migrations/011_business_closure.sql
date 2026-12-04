-- F-T01：功能价值闭环地基三张表（inventory_snapshot / replenishment_policy / replenishment_advice）。
-- DDL 权威来源：施工图纸-终版.md 第 16 章 §16.2.0–§16.2.3（决策 131）、§16.4.1、§16.5、§16.6。
-- 架构落点：技术架构方案.md §15.2 / §15.5（C3 应用服务层，不新增承重墙、不新增组件）。
-- 编号连续：001 → 002 → 004 → 005 → 007 → 008 → 009 → 010 → 011。
--
-- 幂等：CREATE TABLE IF NOT EXISTS + DO $$ 条件建策略/触发器 + GRANT/REVOKE 可重复执行。
-- 通用约定：tenant_id 网关注入；as_of 必填无默认；known_at 必填；三时间字段；
--           证据等级恒三档；simulation_flag 独立水印；RLS fail-closed；建议表 append-only。
-- 明确不做：本迁移不建 demand_sensing_run / scenario_run / value_metric /
--           exception_alert / data_source_status 五表（留给后续任务），
--           不建任何排产 / 下单 / 定价表，无 auto_execute 类字段。

-- ── 1. inventory_snapshot · 库存水位快照（§16.2.1，F-1 / F-4）─────────────────
CREATE TABLE IF NOT EXISTS public.inventory_snapshot (
  snapshot_id       uuid        PRIMARY KEY,
  tenant_id         uuid        NOT NULL,
  sku_id            text        NOT NULL,
  location_id       text        NOT NULL,
  on_hand_qty       numeric     NOT NULL,          -- 补字段1：期初库存绝对量（箱），不接受归一化值
  inbound_qty       numeric     NOT NULL DEFAULT 0,
  allocated_qty     numeric     NOT NULL DEFAULT 0,
  stockout_days     integer     NOT NULL DEFAULT 0, -- 补字段4明细：历史缺货天数
  backlog_qty       numeric     NOT NULL DEFAULT 0, -- 补字段4明细：历史积压量
  unit              text        NOT NULL,
  as_of             timestamptz NOT NULL,          -- 必填、无默认值
  known_at          timestamptz NOT NULL,
  business_known_at timestamptz,
  business_known_approval_ref text,
  occurred_at       timestamptz NOT NULL,
  evidence_grade    text        NOT NULL
    CONSTRAINT ck_inv_snapshot_grade CHECK (evidence_grade IN ('实证','品类默认','人工假设')),
  simulation_flag   boolean     NOT NULL DEFAULT false,
  source_ref        text        NOT NULL,
  CONSTRAINT ck_inv_snapshot_biz_known CHECK (
    business_known_at IS NULL OR (
      business_known_at <= known_at
      AND business_known_approval_ref IS NOT NULL
      AND btrim(business_known_approval_ref) <> '')),
  CONSTRAINT ck_inv_snapshot_uniq UNIQUE (tenant_id, sku_id, location_id, as_of)
);
CREATE INDEX IF NOT EXISTS idx_inv_snapshot_tenant_sku_loc_asof
  ON public.inventory_snapshot (tenant_id, sku_id, location_id, as_of);

-- ── 2. replenishment_policy · 补货策略（§16.2.2，F-1）──────────────────────────
CREATE TABLE IF NOT EXISTS public.replenishment_policy (
  policy_id          uuid        PRIMARY KEY,
  tenant_id          uuid        NOT NULL,
  sku_id             text        NOT NULL,
  location_id        text        NOT NULL,
  lead_time_days     integer     NOT NULL,          -- 补字段2：提前期，>=0
  service_level_target numeric(5,4) NOT NULL,       -- 补字段3：服务水平，严格 0<x<1
  review_period_days integer     NOT NULL,
  safety_stock_method text       NOT NULL,
  reorder_point_method text      NOT NULL,
  policy_version     integer     NOT NULL,
  evidence_grade     text        NOT NULL
    CONSTRAINT ck_repl_policy_grade CHECK (evidence_grade IN ('实证','品类默认','人工假设')),
  simulation_flag    boolean     NOT NULL DEFAULT false,
  as_of              timestamptz NOT NULL,
  known_at           timestamptz NOT NULL,
  occurred_at        timestamptz NOT NULL,
  CONSTRAINT ck_repl_policy_lead CHECK (lead_time_days >= 0),
  CONSTRAINT ck_repl_policy_service CHECK (service_level_target > 0 AND service_level_target < 1),
  CONSTRAINT ck_repl_policy_review CHECK (review_period_days > 0),
  CONSTRAINT ck_repl_policy_uniq UNIQUE (tenant_id, sku_id, location_id, policy_version)
);
CREATE INDEX IF NOT EXISTS idx_repl_policy_tenant_sku_loc_version
  ON public.replenishment_policy (tenant_id, sku_id, location_id, policy_version);

-- ── 3. replenishment_advice · 备货建议（§16.2.3，append-only，F-1）───────────────
CREATE TABLE IF NOT EXISTS public.replenishment_advice (
  advice_id        uuid        PRIMARY KEY,
  tenant_id        uuid        NOT NULL,
  run_ref          uuid        NOT NULL,            -- 指向 forecast_run / sense_run
  policy_ref       uuid        NOT NULL REFERENCES replenishment_policy(policy_id),
  sku_id           text        NOT NULL,
  location_id      text        NOT NULL,
  suggested_qty_low  numeric   NOT NULL,
  suggested_qty_high numeric   NOT NULL,
  service_level    numeric(5,4) NOT NULL,
  actual_basis     text        NOT NULL
    CONSTRAINT ck_repl_advice_basis CHECK (actual_basis IN ('严格','还原','全量')),
  evidence_grade   text        NOT NULL
    CONSTRAINT ck_repl_advice_grade CHECK (evidence_grade IN ('实证','品类默认','人工假设')),
  simulation_flag  boolean     NOT NULL DEFAULT false,
  state            text        NOT NULL
    CONSTRAINT ck_repl_advice_state CHECK (state IN ('草稿','待确认','已确认','已失效')),
  confirmation_ref text,
  as_of            timestamptz NOT NULL,
  known_at         timestamptz NOT NULL,
  occurred_at      timestamptz NOT NULL,
  CONSTRAINT ck_repl_advice_range CHECK (suggested_qty_high >= suggested_qty_low),
  CONSTRAINT ck_repl_advice_confirm CHECK (
    state <> '已确认' OR (
      confirmation_ref IS NOT NULL AND btrim(confirmation_ref) <> ''))
  -- 无 auto_execute 字段：此表不承载任何排产 / 下单 / 定价执行指令。
);
CREATE INDEX IF NOT EXISTS idx_repl_advice_tenant_run_sku_state
  ON public.replenishment_advice (tenant_id, run_ref, sku_id, state);

-- ── RLS：三表统一 last-line 防线（§16.2.0）──────────────────────────────────────
-- current_setting('app.as_of', true) 未设置 -> NULL -> 判定 NULL -> 行不可见（fail-closed）。
DO $$
DECLARE tbl text;
BEGIN
  FOREACH tbl IN ARRAY ARRAY[
    'inventory_snapshot', 'replenishment_policy', 'replenishment_advice'
  ] LOOP
    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', tbl);
    IF NOT EXISTS (
      SELECT 1 FROM pg_policy
      WHERE polname = 'p_' || tbl || '_asof'
        AND polrelid = to_regclass('public.' || tbl)
    ) THEN
      EXECUTE format(
        'CREATE POLICY %I ON public.%I USING '
        '(known_at <= current_setting(''app.as_of'', true)::timestamptz)',
        'p_' || tbl || '_asof', tbl);
    END IF;
  END LOOP;
END $$;

-- ── append-only 物理触发闸：建议表即使被 owner 访问也无 UPDATE / DELETE 路径 ──────
CREATE OR REPLACE FUNCTION public.fn_replenishment_append_only_guard()
RETURNS trigger
LANGUAGE plpgsql
AS $fn$
BEGIN
  RAISE EXCEPTION 'append-only 表 % 拒绝 %：历史只追加不覆盖（施工图纸 §16.2.0）',
    TG_TABLE_NAME, TG_OP;
END
$fn$;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_trigger
    WHERE tgname = 'trg_replenishment_advice_append_only'
      AND tgrelid = to_regclass('public.replenishment_advice')
  ) THEN
    CREATE TRIGGER trg_replenishment_advice_append_only
      BEFORE UPDATE OR DELETE ON public.replenishment_advice
      FOR EACH ROW EXECUTE FUNCTION public.fn_replenishment_append_only_guard();
  END IF;
END $$;

-- ── 角色与授权：建议表只授 INSERT, SELECT（§16.2.0 / §16.2.3）──────────────────
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'role_replenishment_writer') THEN
    CREATE ROLE role_replenishment_writer NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'role_replenishment_auditor') THEN
    CREATE ROLE role_replenishment_auditor NOLOGIN;
  END IF;
END $$;
GRANT USAGE ON SCHEMA public TO role_replenishment_writer, role_replenishment_auditor;

-- 建议表：显式 REVOKE ALL（含 PUBLIC），只授 INSERT / SELECT。
REVOKE ALL ON TABLE public.replenishment_advice FROM PUBLIC;
REVOKE ALL ON TABLE public.replenishment_advice
  FROM role_replenishment_writer, role_replenishment_auditor;
GRANT INSERT ON TABLE public.replenishment_advice TO role_replenishment_writer;
GRANT SELECT ON TABLE public.replenishment_advice
  TO role_replenishment_writer, role_replenishment_auditor;
REVOKE UPDATE, DELETE ON TABLE public.replenishment_advice
  FROM role_replenishment_writer, role_replenishment_auditor, PUBLIC;

-- 快照/策略表：只追加版本行，不覆盖历史（§16.2.0），同样无 UPDATE / DELETE 路径。
DO $$
DECLARE tbl text;
BEGIN
  FOREACH tbl IN ARRAY ARRAY['inventory_snapshot', 'replenishment_policy'] LOOP
    EXECUTE format('REVOKE ALL ON TABLE public.%I FROM PUBLIC', tbl);
    EXECUTE format('REVOKE ALL ON TABLE public.%I FROM role_replenishment_writer, '
                   'role_replenishment_auditor', tbl);
    EXECUTE format('GRANT INSERT ON TABLE public.%I TO role_replenishment_writer', tbl);
    EXECUTE format('GRANT SELECT ON TABLE public.%I TO role_replenishment_writer, '
                   'role_replenishment_auditor', tbl);
    EXECUTE format('REVOKE UPDATE, DELETE ON TABLE public.%I FROM '
                   'role_replenishment_writer, role_replenishment_auditor, PUBLIC', tbl);
  END LOOP;
END $$;
