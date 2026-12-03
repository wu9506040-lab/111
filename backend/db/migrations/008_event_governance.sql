-- SDD-M2-SPEC-E6：事件时间治理物理底座（事件子闸 3）。
-- DDL 权威来源：施工图纸 §9.2.2（event 表完整 DDL + 三索引）、§9.2.3（列级权限）、
--               §9.3.2（三个 IMMUTABLE 判定函数）、§9.3.3（v_event_asof + RLS）、
--               §9.3.4（v_event_calendar）。
-- 时间口径逐字复用 §3.2.1 / core/temporal/knowledge_time.py：
--   knowledge_time = COALESCE(business_known_at, known_at)；ingest_at / occurred_at 不作知识边界。
-- 幂等：CREATE TABLE IF NOT EXISTS + 约束/角色/策略条件补建 + 函数 CREATE OR REPLACE；
--       005 的占位 v_event_asof 返回列与本迁移不同，必须先 DROP 再 CREATE（PG 不允许改返回列）。
-- 承重墙：类别生成列物理强制、审批引用 CHECK、as_of 强制 + RLS、列级权限；均不砍。

-- ---------- 1. STD.event 事件表（施工图纸 §9.2.2） ----------
CREATE TABLE IF NOT EXISTS event (
  event_id                    uuid          PRIMARY KEY,
  tenant_id                   uuid          NOT NULL,
  event_type                  text          NOT NULL,
  entity_keys                 jsonb         NOT NULL,
  occurred_at                 timestamptz   NOT NULL,
  event_end_at                timestamptz,
  impact_strength             numeric       NOT NULL,
  source_system               text          NOT NULL,
  created_by                  text          NOT NULL,
  known_at                    timestamptz   NOT NULL,
  business_known_at           timestamptz,
  business_known_source       text,
  business_known_approval_ref text,
  derived_category            text          GENERATED ALWAYS AS (
    CASE WHEN business_known_at IS NOT NULL
         THEN '已知计划事件'
         ELSE '事后确认事件'
    END
  ) STORED,
  ingest_at                   timestamptz   NOT NULL,
  version_seq                 integer       NOT NULL DEFAULT 1,
  source_ref                  text          NOT NULL,
  audit_ref                   text,
  created_at                  timestamptz   NOT NULL DEFAULT now(),

  CONSTRAINT uq_event_version UNIQUE
    (tenant_id, event_type, entity_keys, occurred_at, version_seq),

  CONSTRAINT ck_known_after_ingest CHECK (known_at >= ingest_at),
  CONSTRAINT ck_event_window CHECK (
      event_end_at IS NULL OR occurred_at <= event_end_at),
  CONSTRAINT ck_event_impact CHECK (
      impact_strength >= 0 AND impact_strength <= 1),

  CONSTRAINT ck_biz_known_order CHECK (
      business_known_at IS NULL OR business_known_at <= known_at),
  CONSTRAINT ck_biz_known_approval CHECK (
      (business_known_at IS NULL) = (business_known_approval_ref IS NULL)),
  CONSTRAINT ck_biz_known_source CHECK (
      (business_known_at IS NULL) = (business_known_source IS NULL))
);

-- 半初始化自愈：表已存在但约束缺失时按权威定义补建，约束名逐字一致。
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                 WHERE conname = 'uq_event_version' AND conrelid = 'event'::regclass) THEN
    ALTER TABLE event ADD CONSTRAINT uq_event_version UNIQUE
      (tenant_id, event_type, entity_keys, occurred_at, version_seq);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                 WHERE conname = 'ck_known_after_ingest' AND conrelid = 'event'::regclass) THEN
    ALTER TABLE event ADD CONSTRAINT ck_known_after_ingest CHECK (known_at >= ingest_at);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                 WHERE conname = 'ck_event_window' AND conrelid = 'event'::regclass) THEN
    ALTER TABLE event ADD CONSTRAINT ck_event_window CHECK (
      event_end_at IS NULL OR occurred_at <= event_end_at);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                 WHERE conname = 'ck_event_impact' AND conrelid = 'event'::regclass) THEN
    ALTER TABLE event ADD CONSTRAINT ck_event_impact CHECK (
      impact_strength >= 0 AND impact_strength <= 1);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                 WHERE conname = 'ck_biz_known_order' AND conrelid = 'event'::regclass) THEN
    ALTER TABLE event ADD CONSTRAINT ck_biz_known_order CHECK (
      business_known_at IS NULL OR business_known_at <= known_at);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                 WHERE conname = 'ck_biz_known_approval' AND conrelid = 'event'::regclass) THEN
    ALTER TABLE event ADD CONSTRAINT ck_biz_known_approval CHECK (
      (business_known_at IS NULL) = (business_known_approval_ref IS NULL));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                 WHERE conname = 'ck_biz_known_source' AND conrelid = 'event'::regclass) THEN
    ALTER TABLE event ADD CONSTRAINT ck_biz_known_source CHECK (
      (business_known_at IS NULL) = (business_known_source IS NULL));
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_event_asof ON event (tenant_id, occurred_at, known_at);
CREATE INDEX IF NOT EXISTS idx_event_biz_asof ON event (tenant_id, business_known_at)
  WHERE business_known_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_event_category ON event (tenant_id, derived_category, occurred_at);

-- 审计外键：§9.2.2 引用 meta.ai_suggestion(suggestion_id)。该表由 M3 审核服务建，
-- 未建时跳过 FK（不砍约束定义，仅延后实例化），建表后重跑本迁移即补上。
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.tables
             WHERE table_schema = 'meta' AND table_name = 'ai_suggestion')
     AND NOT EXISTS (SELECT 1 FROM pg_constraint
                     WHERE conname = 'fk_event_audit' AND conrelid = 'event'::regclass) THEN
    ALTER TABLE event ADD CONSTRAINT fk_event_audit
      FOREIGN KEY (audit_ref) REFERENCES meta.ai_suggestion(suggestion_id);
  END IF;
END $$;

-- ---------- 2. 三个 IMMUTABLE 判定函数（施工图纸 §9.3.2） ----------
CREATE OR REPLACE FUNCTION fn_event_known_time(
  p_known_at          timestamptz,
  p_business_known_at timestamptz
) RETURNS timestamptz AS $$
  SELECT COALESCE(p_business_known_at, p_known_at)
$$ LANGUAGE sql IMMUTABLE;

CREATE OR REPLACE FUNCTION fn_event_available_at(
  p_known_at          timestamptz,
  p_business_known_at timestamptz,
  p_origin            timestamptz
) RETURNS text AS $$
  SELECT CASE
    WHEN COALESCE(p_business_known_at, p_known_at) <= p_origin
      THEN '可用'
    ELSE '排除'
  END
$$ LANGUAGE sql IMMUTABLE;

CREATE OR REPLACE FUNCTION fn_event_exclusion_reason(
  p_known_at          timestamptz,
  p_business_known_at timestamptz,
  p_origin            timestamptz
) RETURNS text AS $$
  SELECT CASE
    WHEN COALESCE(p_business_known_at, p_known_at) <= p_origin THEN NULL
    WHEN p_business_known_at IS NOT NULL
      THEN 'EVENT_BIZ_KNOWN_AFTER_ORIGIN'
    ELSE 'EVENT_KNOWN_AFTER_ORIGIN'
  END
$$ LANGUAGE sql IMMUTABLE;

-- ---------- 3. 强制 as_of 取数视图（施工图纸 §9.3.3） ----------
DROP FUNCTION IF EXISTS v_event_asof(timestamptz);
CREATE FUNCTION v_event_asof(p_as_of timestamptz)
RETURNS TABLE (
  event_id          uuid,
  tenant_id         uuid,
  event_type        text,
  entity_keys       jsonb,
  occurred_at       timestamptz,
  event_end_at      timestamptz,
  impact_strength   numeric,
  known_time        timestamptz,
  known_time_source text,
  derived_category  text,
  business_known_approval_ref text,
  source_system     text
) AS $$
  SELECT
    e.event_id, e.tenant_id, e.event_type, e.entity_keys,
    e.occurred_at, e.event_end_at, e.impact_strength,
    fn_event_known_time(e.known_at, e.business_known_at) AS known_time,
    CASE WHEN e.business_known_at IS NOT NULL
         THEN 'business_declared' ELSE 'first_ingest' END AS known_time_source,
    e.derived_category,
    e.business_known_approval_ref,
    e.source_system
  FROM event e
  WHERE fn_event_known_time(e.known_at, e.business_known_at) <= p_as_of
$$ LANGUAGE sql STABLE;

ALTER TABLE event ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS event_asof_guard ON event;
CREATE POLICY event_asof_guard ON event FOR SELECT
  USING (fn_event_known_time(known_at, business_known_at)
         <= current_setting('app.as_of', true)::timestamptz);

-- ---------- 4. 事件日历展示视图（施工图纸 §9.3.4） ----------
CREATE OR REPLACE VIEW v_event_calendar AS
SELECT
  e.*,
  fn_event_known_time(e.known_at, e.business_known_at) AS known_time,
  e.derived_category AS category_display,
  CASE WHEN e.business_known_at IS NOT NULL
       THEN '审批放宽' ELSE '保守首获知' END AS category_reason
FROM event e;

-- ---------- 5. 用途分离角色与列级权限（施工图纸 §9.2.3） ----------
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'role_event_writer') THEN
    CREATE ROLE role_event_writer NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'role_event_approver') THEN
    CREATE ROLE role_event_approver NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'role_app_default') THEN
    CREATE ROLE role_app_default NOLOGIN;
  END IF;
END $$;

GRANT INSERT, SELECT ON event TO role_event_writer;
-- 与 002 同款：先撤表级 UPDATE，再逐列白名单授权，确保五列物理不可写。
REVOKE UPDATE ON event FROM role_event_writer;
GRANT UPDATE (
  tenant_id, event_type, entity_keys, occurred_at, event_end_at,
  impact_strength, source_system, version_seq, source_ref, audit_ref
) ON event TO role_event_writer;
GRANT UPDATE (business_known_at, business_known_source, business_known_approval_ref)
  ON event TO role_event_approver;
REVOKE SELECT ON event FROM role_app_default;

COMMENT ON COLUMN event.derived_category IS
  'SDD-M2-SPEC-E6：系统生成列，业务可知时间非空即已知计划事件；任何写入路径不可指定（决策 77）';
COMMENT ON COLUMN event.business_known_at IS
  'SDD-M2-SPEC-E6：经审批才可放宽的知识边界；与 source/approval_ref 同生共死且 <= known_at';
COMMENT ON FUNCTION v_event_asof(timestamptz) IS
  'SDD-M2-SPEC-E6：事件查询唯一入口，无默认 as_of；只返回 known_time <= p_as_of 的行';
