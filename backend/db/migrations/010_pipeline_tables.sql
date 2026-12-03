-- S-PIPE-T01 / A21 / A36：八步自动建因子流水线九张新表 + append-only 事件子表。
-- DDL 权威来源：施工图纸-终版.md 第 15 章 §15.2.0–§15.2.10（决策 121）、§15.8（决策 128）、
--               8步流水线-设计.md §1、SDD规格-8步流水线.md A21/A36。
-- 幂等：CREATE ... IF NOT EXISTS + DO $$ 条件补建策略/角色 + GRANT/REVOKE 可重复执行。
-- 编号连续：001 → 002 → 004 → 005 → 007 → 008 → 009 → 010。
--
-- 物理约定（九表统一 + 事件子表）：
--   租户锚 tenant_id（网关注入，参与所有索引前缀）；
--   三时间字段 as_of（必填、无默认值、无回填）/ known_at（必填）/ business_known_at（可空，
--     非空必带审批引用且 <= known_at）；附加 occurred_at（必填）；
--   每表启用 RLS：known_at <= current_setting('app.as_of', true)::timestamptz；
--   审计类四表仅授 INSERT, SELECT，无 UPDATE/DELETE 路径。

-- ── 1. pipeline_probe_report · 探查报告（§15.2.1）───────────────────────────────
CREATE TABLE IF NOT EXISTS public.pipeline_probe_report (
  report_id                uuid        PRIMARY KEY,
  tenant_id                uuid        NOT NULL,
  source_ref               text        NOT NULL,
  field_type               text        NOT NULL,
  time_granularity         text        NOT NULL,
  timestamp_column         text,
  known_at_derivable       boolean     NOT NULL,
  known_at_basis           text        NOT NULL,
  coverage                 numeric,
  null_rate                numeric,
  unit_inferred            text,
  row_count                bigint      NOT NULL,
  probe_verdict            text        NOT NULL,
  as_of                    timestamptz NOT NULL,
  known_at                 timestamptz NOT NULL,
  business_known_at        timestamptz,
  business_known_approval_ref text,
  occurred_at              timestamptz NOT NULL,
  CONSTRAINT ck_probe_basis CHECK (known_at_basis IN ('event_time', 'first_ingest')),
  CONSTRAINT ck_probe_verdict CHECK (probe_verdict IN ('通过', '不通过', '证据不足')),
  CONSTRAINT ck_probe_biz_known CHECK (
    business_known_at IS NULL OR (
      business_known_approval_ref IS NOT NULL
      AND btrim(business_known_approval_ref) <> ''
      AND business_known_at <= known_at))
);
CREATE INDEX IF NOT EXISTS idx_probe_report_tenant_source_asof
  ON public.pipeline_probe_report (tenant_id, source_ref, as_of);

-- ── 2. pipeline_caliber_confirmation · 口径确认（§15.2.2）───────────────────────
CREATE TABLE IF NOT EXISTS public.pipeline_caliber_confirmation (
  confirmation_id           uuid        PRIMARY KEY,
  tenant_id                 uuid        NOT NULL,
  report_ref                text        NOT NULL,
  factor_set_group          text        NOT NULL,
  three_answers             jsonb       NOT NULL,
  known_at_strategy         text        NOT NULL,
  business_known_approval_ref text,
  coverage_sample_n         integer     NOT NULL,
  confirmation_ref          text        NOT NULL,
  outlier_handling          jsonb,
  status                    text        NOT NULL DEFAULT '草稿',
  as_of                     timestamptz NOT NULL,
  known_at                  timestamptz NOT NULL,
  business_known_at         timestamptz,
  occurred_at               timestamptz NOT NULL,
  CONSTRAINT ck_caliber_status CHECK (status IN ('草稿', '待确认', '已确认')),
  CONSTRAINT ck_caliber_strategy CHECK (
    known_at_strategy IN ('event_time', 'first_ingest', 'business_declared')),
  CONSTRAINT ck_caliber_approval CHECK (
    known_at_strategy <> 'business_declared'
    OR (business_known_approval_ref IS NOT NULL
        AND btrim(business_known_approval_ref) <> '')),
  CONSTRAINT ck_caliber_sample CHECK (coverage_sample_n >= 30),
  CONSTRAINT ck_caliber_confirmation_ref CHECK (
    status <> '已确认' OR (confirmation_ref IS NOT NULL AND btrim(confirmation_ref) <> '')),
  CONSTRAINT ck_caliber_biz_known CHECK (
    business_known_at IS NULL
    OR (business_known_approval_ref IS NOT NULL
        AND business_known_at <= known_at))
);
CREATE INDEX IF NOT EXISTS idx_caliber_confirm_tenant_report_status
  ON public.pipeline_caliber_confirmation (tenant_id, report_ref, status);

-- ── 3. pipeline_impact_candidate · 影响面候选（§15.2.3）─────────────────────────
CREATE TABLE IF NOT EXISTS public.pipeline_impact_candidate (
  candidate_id      uuid        PRIMARY KEY,
  tenant_id         uuid        NOT NULL,
  caliber_ref       text        NOT NULL,
  group_ref         text        NOT NULL,
  feature_ref       text,
  coefficient_type  text        NOT NULL,
  detrend_method    text        NOT NULL,
  lag_k             integer     NOT NULL,
  n_comparisons     integer     NOT NULL,
  alpha_family      numeric     NOT NULL,
  ci_lower          numeric,
  actual_basis      text        NOT NULL,
  evidence_grade    text        NOT NULL,
  verdict           text        NOT NULL,
  shift_check       jsonb,
  group_consistency numeric,
  as_of             timestamptz NOT NULL,
  known_at          timestamptz NOT NULL,
  business_known_at timestamptz,
  business_known_approval_ref text,
  occurred_at       timestamptz NOT NULL,
  CONSTRAINT ck_impact_verdict CHECK (verdict IN ('待验证', '证据不足')),
  CONSTRAINT ck_impact_grade CHECK (evidence_grade IN ('品类默认', '人工假设')),
  CONSTRAINT ck_impact_basis CHECK (actual_basis IN ('严格', '还原', '全量')),
  CONSTRAINT ck_impact_comparisons CHECK (n_comparisons > 0),
  CONSTRAINT ck_impact_biz_known CHECK (
    business_known_at IS NULL OR (
      business_known_approval_ref IS NOT NULL
      AND btrim(business_known_approval_ref) <> ''
      AND business_known_at <= known_at))
);
CREATE INDEX IF NOT EXISTS idx_impact_cand_tenant_caliber_verdict_lag
  ON public.pipeline_impact_candidate (tenant_id, caliber_ref, verdict, lag_k);

-- ── 4. pipeline_robustness_result · 稳健性检验结果（§15.2.4）────────────────────
CREATE TABLE IF NOT EXISTS public.pipeline_robustness_result (
  result_id         uuid        PRIMARY KEY,
  tenant_id         uuid        NOT NULL,
  candidate_ref     text        NOT NULL,
  gate_name         text        NOT NULL,
  split_rule        text        NOT NULL,
  threshold         text        NOT NULL,
  measured_ref      text        NOT NULL,
  verdict           text        NOT NULL,
  protocol_ref      text        NOT NULL,
  actual_basis      text        NOT NULL,
  evidence_grade    text        NOT NULL,
  executor          text        NOT NULL DEFAULT '系统',
  as_of             timestamptz NOT NULL,
  known_at          timestamptz NOT NULL,
  business_known_at timestamptz,
  business_known_approval_ref text,
  occurred_at       timestamptz NOT NULL,
  CONSTRAINT ck_robust_gate CHECK (gate_name IN ('分时段', '分群', '留出集')),
  CONSTRAINT ck_robust_verdict CHECK (verdict IN ('通过', '不通过', '证据不足')),
  CONSTRAINT ck_robust_grade CHECK (evidence_grade IN ('实证', '品类默认', '人工假设')),
  CONSTRAINT ck_robust_basis CHECK (actual_basis IN ('严格', '还原', '全量')),
  CONSTRAINT ck_robust_biz_known CHECK (
    business_known_at IS NULL OR (
      business_known_approval_ref IS NOT NULL
      AND btrim(business_known_approval_ref) <> ''
      AND business_known_at <= known_at))
);
CREATE INDEX IF NOT EXISTS idx_robust_result_tenant_candidate_gate
  ON public.pipeline_robustness_result (tenant_id, candidate_ref, gate_name);

-- ── 5. pipeline_elimination_audit · 淘汰审计（append-only，§15.2.5）─────────────
CREATE TABLE IF NOT EXISTS public.pipeline_elimination_audit (
  event_id            uuid        PRIMARY KEY,
  tenant_id           uuid        NOT NULL,
  candidate_ref       text        NOT NULL,
  feature_ref         text,
  version             text        NOT NULL,
  experiment_id       text,
  failed_gate         text        NOT NULL,
  gate_thresholds_ref text        NOT NULL,
  n_comparisons       integer     NOT NULL,
  alpha_family        numeric     NOT NULL,
  evidence_grade      text        NOT NULL,
  executor            text        NOT NULL DEFAULT '系统',
  reason_code         text        NOT NULL,
  reason_text         text        NOT NULL,
  event_ref           text        NOT NULL,
  as_of               timestamptz NOT NULL,
  known_at            timestamptz NOT NULL,
  business_known_at   timestamptz,
  business_known_approval_ref text,
  occurred_at         timestamptz NOT NULL,
  CONSTRAINT ck_elim_reason CHECK (
    btrim(reason_code) <> '' AND btrim(reason_text) <> ''),
  CONSTRAINT ck_elim_biz_known CHECK (
    business_known_at IS NULL OR (
      business_known_approval_ref IS NOT NULL
      AND btrim(business_known_approval_ref) <> ''
      AND business_known_at <= known_at))
);
CREATE INDEX IF NOT EXISTS idx_elim_audit_tenant_candidate_event
  ON public.pipeline_elimination_audit (tenant_id, candidate_ref, event_id);

-- ── 6. pipeline_factor_lifecycle · 因子生命周期（append-only，§15.2.6）──────────
CREATE TABLE IF NOT EXISTS public.pipeline_factor_lifecycle (
  lifecycle_id      uuid        PRIMARY KEY,
  tenant_id         uuid        NOT NULL,
  feature_id        text        NOT NULL,
  version           text        NOT NULL,
  state             text        NOT NULL,
  from_state        text,
  confirmation_ref  text,
  promote_ref       text,
  evidence_grade    text        NOT NULL,
  owner_role        text        NOT NULL,
  actor             text        NOT NULL,
  reason_code       text,
  event_ref         text        NOT NULL,
  as_of             timestamptz NOT NULL,
  known_at          timestamptz NOT NULL,
  business_known_at timestamptz,
  business_known_approval_ref text,
  occurred_at       timestamptz NOT NULL,
  CONSTRAINT ck_life_state CHECK (state IN (
    '已注册未启用', '待确认', '已同意', '已发布', '跟踪中', '稳定', '预警', '降级')),
  CONSTRAINT ck_life_promote_ref CHECK (
    state <> '已发布' OR (promote_ref IS NOT NULL AND btrim(promote_ref) <> '')),
  CONSTRAINT ck_life_biz_known CHECK (
    business_known_at IS NULL OR (
      business_known_approval_ref IS NOT NULL
      AND btrim(business_known_approval_ref) <> ''
      AND business_known_at <= known_at))
);
CREATE INDEX IF NOT EXISTS idx_factor_life_tenant_feature_state_ver
  ON public.pipeline_factor_lifecycle (tenant_id, feature_id, state, version);

-- ── 7. pipeline_tracking_weekly · 8 周跟踪数据（§15.2.7）───────────────────────
CREATE TABLE IF NOT EXISTS public.pipeline_tracking_weekly (
  track_id          uuid        PRIMARY KEY,
  tenant_id         uuid        NOT NULL,
  feature_id        text        NOT NULL,
  version           text        NOT NULL,
  promote_ref       text        NOT NULL,
  week_index        integer     NOT NULL,
  wape              numeric,
  baseline_wape     numeric,
  delta_pp          numeric,
  ci_lower          numeric,
  n_points          integer     NOT NULL,
  actual_basis      text        NOT NULL,
  evidence_grade    text        NOT NULL,
  verdict           text        NOT NULL,
  sample_ref        text        NOT NULL,
  as_of             timestamptz NOT NULL,
  known_at          timestamptz NOT NULL,
  business_known_at timestamptz,
  business_known_approval_ref text,
  occurred_at       timestamptz NOT NULL,
  CONSTRAINT ck_track_week CHECK (week_index BETWEEN 1 AND 8),
  CONSTRAINT ck_track_points CHECK (n_points >= 0),
  CONSTRAINT ck_track_verdict CHECK (verdict IN ('通过', '不通过', '证据不足')),
  CONSTRAINT ck_track_basis CHECK (actual_basis IN ('严格', '还原', '全量')),
  CONSTRAINT ck_track_insufficient CHECK (
    n_points >= 400 OR (wape IS NULL AND delta_pp IS NULL)),
  CONSTRAINT ck_track_biz_known CHECK (
    business_known_at IS NULL OR (
      business_known_approval_ref IS NOT NULL
      AND btrim(business_known_approval_ref) <> ''
      AND business_known_at <= known_at))
);
CREATE INDEX IF NOT EXISTS idx_tracking_weekly_tenant_feature_promote_week
  ON public.pipeline_tracking_weekly (tenant_id, feature_id, promote_ref, week_index);

-- ── 8. pipeline_demotion_alert · 降级事件告警（append-only，§15.2.8）────────────
CREATE TABLE IF NOT EXISTS public.pipeline_demotion_alert (
  alert_id          uuid        PRIMARY KEY,
  tenant_id         uuid        NOT NULL,
  feature_id        text        NOT NULL,
  version           text        NOT NULL,
  promote_ref       text        NOT NULL,
  week_index        integer     NOT NULL,
  delta_pp          numeric,
  ci_lower          numeric,
  n_points          integer     NOT NULL,
  conditions_met    jsonb       NOT NULL,
  alert_type        text        NOT NULL,
  cause_class       text        NOT NULL,
  notice_ref        text,
  wording_ref       text        NOT NULL,
  event_ref         text        NOT NULL,
  as_of             timestamptz NOT NULL,
  known_at          timestamptz NOT NULL,
  business_known_at timestamptz,
  business_known_approval_ref text,
  occurred_at       timestamptz NOT NULL,
  CONSTRAINT ck_alert_type CHECK (alert_type IN ('效果预警', '降级通知')),
  CONSTRAINT ck_alert_cause CHECK (cause_class IN ('因子失效', '外部环境变化')),
  CONSTRAINT ck_alert_week CHECK (week_index BETWEEN 1 AND 8),
  CONSTRAINT ck_alert_demote_conditions CHECK (
    alert_type <> '降级通知' OR conditions_met::text NOT LIKE '%false%'),
  CONSTRAINT ck_alert_biz_known CHECK (
    business_known_at IS NULL OR (
      business_known_approval_ref IS NOT NULL
      AND btrim(business_known_approval_ref) <> ''
      AND business_known_at <= known_at))
);
CREATE INDEX IF NOT EXISTS idx_demotion_alert_tenant_feature_type_asof
  ON public.pipeline_demotion_alert (tenant_id, feature_id, alert_type, as_of);

-- ── 9. pipeline_trace_card · 状态卡主表（当前态可更新，§15.2.9）─────────────────
CREATE TABLE IF NOT EXISTS public.pipeline_trace_card (
  tenant_id         uuid        NOT NULL,
  source_ref        text        NOT NULL,
  probe_report_ref  text,
  stage             text        NOT NULL,
  verdict           text        NOT NULL,
  admission_state   text        NOT NULL,
  source_label      jsonb       NOT NULL DEFAULT '[]'::jsonb,
  subgroup_scope    jsonb,
  stop_reason_code  text,
  stop_reason_human text,
  next_action       text,
  evidence_ref      text,
  as_of             timestamptz NOT NULL,
  known_at          timestamptz NOT NULL,
  business_known_at timestamptz,
  business_known_approval_ref text,
  occurred_at       timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, source_ref),
  CONSTRAINT ck_trace_stage CHECK (stage IN (
    '接入', '探查', '口径确认', '影响面', '建因子', '回测', '稳健性',
    '推送', '生效', '监控', '终止')),
  CONSTRAINT ck_trace_verdict CHECK (verdict IN (
    '通过', '不通过', '证据不足', '待客户确认', '挂观察', '已终止')),
  CONSTRAINT ck_trace_admission CHECK (admission_state IN ('启用', '观察', '限子群', '拒绝')),
  CONSTRAINT ck_trace_next_action CHECK (next_action IN (
    '补时间戳', '确认口径', '补历史攒够 8-12 周', '补充说明后重提', '无需操作')),
  CONSTRAINT ck_trace_biz_known CHECK (
    business_known_at IS NULL OR (
      business_known_approval_ref IS NOT NULL
      AND btrim(business_known_approval_ref) <> ''
      AND business_known_at <= known_at))
);
CREATE INDEX IF NOT EXISTS idx_trace_card_tenant_source_asof
  ON public.pipeline_trace_card (tenant_id, source_ref, as_of);

-- ── 9b. pipeline_trace_event · append-only 事件子表（§15.2.9）───────────────────
CREATE TABLE IF NOT EXISTS public.pipeline_trace_event (
  event_id          uuid        PRIMARY KEY,
  tenant_id         uuid        NOT NULL,
  source_ref        text        NOT NULL,
  from_stage        text,
  to_stage          text        NOT NULL,
  from_verdict      text,
  to_verdict        text        NOT NULL,
  stop_reason_code  text,
  event_ref         text        NOT NULL,
  as_of             timestamptz NOT NULL,
  known_at          timestamptz NOT NULL,
  business_known_at timestamptz,
  business_known_approval_ref text,
  occurred_at       timestamptz NOT NULL,
  CONSTRAINT ck_trace_event_biz_known CHECK (
    business_known_at IS NULL OR (
      business_known_approval_ref IS NOT NULL
      AND btrim(business_known_approval_ref) <> ''
      AND business_known_at <= known_at))
);
CREATE INDEX IF NOT EXISTS idx_trace_event_tenant_source_event
  ON public.pipeline_trace_event (tenant_id, source_ref, event_id);

-- ── RLS：十张表统一 last-line 防线（§15.2.0）────────────────────────────────────
DO $$
DECLARE tbl text;
BEGIN
  FOREACH tbl IN ARRAY ARRAY[
    'pipeline_probe_report', 'pipeline_caliber_confirmation',
    'pipeline_impact_candidate', 'pipeline_robustness_result',
    'pipeline_elimination_audit', 'pipeline_factor_lifecycle',
    'pipeline_tracking_weekly', 'pipeline_demotion_alert',
    'pipeline_trace_card', 'pipeline_trace_event'
  ] LOOP
    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', tbl);
    IF NOT EXISTS (
      SELECT 1 FROM pg_policy
      WHERE polname = 'p_' || tbl || '_asof' AND polrelid = to_regclass('public.' || tbl)
    ) THEN
      EXECUTE format(
        'CREATE POLICY %I ON public.%I USING '
        '(known_at <= current_setting(''app.as_of'', true)::timestamptz)',
        'p_' || tbl || '_asof', tbl);
    END IF;
  END LOOP;
END $$;

-- ── append-only 物理触发闸：即使绕过授权也无 UPDATE/DELETE 路径（A21）────────────
-- 授权层只约束应用角色；触发闸把「不可覆盖历史」下沉到行级，owner 亦受约束。
CREATE OR REPLACE FUNCTION public.fn_pipeline_append_only_guard()
RETURNS trigger
LANGUAGE plpgsql
AS $fn$
BEGIN
  RAISE EXCEPTION 'append-only 表 % 拒绝 %：历史只追加不覆盖（施工图纸 §15.2.0）',
    TG_TABLE_NAME, TG_OP;
END
$fn$;

DO $$
DECLARE tbl text;
BEGIN
  FOREACH tbl IN ARRAY ARRAY[
    'pipeline_elimination_audit', 'pipeline_factor_lifecycle',
    'pipeline_demotion_alert', 'pipeline_trace_event'
  ] LOOP
    IF NOT EXISTS (
      SELECT 1 FROM pg_trigger
      WHERE tgname = 'trg_' || tbl || '_append_only'
        AND tgrelid = to_regclass('public.' || tbl)
    ) THEN
      EXECUTE format(
        'CREATE TRIGGER %I BEFORE UPDATE OR DELETE ON public.%I '
        'FOR EACH ROW EXECUTE FUNCTION public.fn_pipeline_append_only_guard()',
        'trg_' || tbl || '_append_only', tbl);
    END IF;
  END LOOP;
END $$;

-- ── 角色与授权：审计四表 append-only（A21：无 UPDATE/DELETE 路径）────────────────
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'role_pipeline_writer') THEN
    CREATE ROLE role_pipeline_writer NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'role_pipeline_auditor') THEN
    CREATE ROLE role_pipeline_auditor NOLOGIN;
  END IF;
END $$;
GRANT USAGE ON SCHEMA public TO role_pipeline_writer, role_pipeline_auditor;

-- 审计类四表：显式 REVOKE ALL（含 PUBLIC）后只授 INSERT, SELECT。
DO $$
DECLARE tbl text;
BEGIN
  FOREACH tbl IN ARRAY ARRAY[
    'pipeline_elimination_audit', 'pipeline_factor_lifecycle',
    'pipeline_demotion_alert', 'pipeline_trace_event'
  ] LOOP
    EXECUTE format('REVOKE ALL ON TABLE public.%I FROM PUBLIC', tbl);
    EXECUTE format('REVOKE ALL ON TABLE public.%I FROM role_pipeline_writer, '
                   'role_pipeline_auditor', tbl);
    EXECUTE format('GRANT INSERT ON TABLE public.%I TO role_pipeline_writer', tbl);
    EXECUTE format('GRANT SELECT ON TABLE public.%I TO role_pipeline_writer, '
                   'role_pipeline_auditor', tbl);
    EXECUTE format('REVOKE UPDATE, DELETE ON TABLE public.%I FROM '
                   'role_pipeline_writer, role_pipeline_auditor, PUBLIC', tbl);
  END LOOP;
END $$;

-- 业务类六表：写入与读；状态卡主表可更新当前态，但无 DELETE 授权。
DO $$
DECLARE tbl text;
BEGIN
  FOREACH tbl IN ARRAY ARRAY[
    'pipeline_probe_report', 'pipeline_caliber_confirmation',
    'pipeline_impact_candidate', 'pipeline_robustness_result',
    'pipeline_tracking_weekly'
  ] LOOP
    EXECUTE format('REVOKE ALL ON TABLE public.%I FROM PUBLIC', tbl);
    EXECUTE format('REVOKE ALL ON TABLE public.%I FROM role_pipeline_writer, '
                   'role_pipeline_auditor', tbl);
    EXECUTE format('GRANT INSERT, SELECT ON TABLE public.%I TO role_pipeline_writer', tbl);
    EXECUTE format('GRANT SELECT ON TABLE public.%I TO role_pipeline_auditor', tbl);
  END LOOP;
END $$;
REVOKE ALL ON TABLE public.pipeline_trace_card FROM PUBLIC;
REVOKE ALL ON TABLE public.pipeline_trace_card FROM role_pipeline_writer, role_pipeline_auditor;
GRANT INSERT, SELECT, UPDATE ON TABLE public.pipeline_trace_card TO role_pipeline_writer;
GRANT SELECT ON TABLE public.pipeline_trace_card TO role_pipeline_auditor;
REVOKE DELETE ON TABLE public.pipeline_trace_card FROM role_pipeline_writer,
  role_pipeline_auditor, PUBLIC;
