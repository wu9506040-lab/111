-- SDD-T01-SPEC-3.3 / S-T01-T04（005）：强制 as_of 表函数 + RLS——W1/W3 物理底座第三层。
-- 权威来源：施工图纸 §3.2.2（四表函数/asof_guard）、§3.2.1（知识边界）、
--           T01技术方案 §3.3（四个单参数同构视图）、SDD规格-T01.md §数据契约。
--
-- A9 截断口径逐字复用 backend/app/core/temporal/knowledge_time.py 的 docstring（T03）：
--     knowledge_time(row) = COALESCE(row.business_known_at, row.known_at)
--     is_visible(row, as_of) = knowledge_time(row) <= as_of
-- 同一实体键 + 时间桶取 version_seq 最大值；ingest_at / occurred_at 均不作知识边界。
--
-- 幂等：CREATE OR REPLACE FUNCTION + DROP POLICY IF EXISTS + ENABLE RLS 均可重复执行。
-- T01 阶段底层仅有 fact_demand 一张事实表（002 建立），四个同构表函数统一指向该底座；
-- 各域特化底层表（feature_value/event/fact_actual）由 T02+ 建表后按施工图纸 §3.2.2 在使用点扩展。

-- ---------- v_fact_asof：销量事实（施工图纸 §3.2.2） ----------
CREATE OR REPLACE FUNCTION v_fact_asof(p_as_of timestamptz)
RETURNS TABLE (
  tenant_id uuid,
  entity_keys jsonb,
  time_bucket timestamptz,
  measure text,
  value numeric,
  unit text,
  currency text,
  status text,
  quality_flag text,
  occurred_at timestamptz,
  known_at timestamptz,
  business_known_at timestamptz,
  business_known_source text,
  business_known_approval_ref text,
  version_seq integer,
  source_ref text,
  mapping_version text,
  cleaning_rule_version text,
  ingest_at timestamptz
)
LANGUAGE sql
STABLE
AS $$
  SELECT f.tenant_id, f.entity_keys, f.time_bucket, f.measure, f.value, f.unit,
         f.currency, f.status, f.quality_flag, f.occurred_at, f.known_at,
         f.business_known_at, f.business_known_source, f.business_known_approval_ref,
         f.version_seq, f.source_ref, f.mapping_version, f.cleaning_rule_version, f.ingest_at
  FROM fact_demand f
  WHERE COALESCE(f.business_known_at, f.known_at) <= p_as_of
    AND f.version_seq = (
      SELECT MAX(f2.version_seq)
      FROM fact_demand f2
      WHERE f2.tenant_id = f.tenant_id
        AND f2.entity_keys = f.entity_keys
        AND f2.time_bucket = f.time_bucket
        AND f2.measure = f.measure
        AND COALESCE(f2.business_known_at, f2.known_at) <= p_as_of
    )
$$;

-- ---------- v_feature_asof：特征/因子物化值（为 G06/G07 预留，SDD规格 §数据契约） ----------
CREATE OR REPLACE FUNCTION v_feature_asof(p_as_of timestamptz)
RETURNS TABLE (
  tenant_id uuid,
  entity_keys jsonb,
  time_bucket timestamptz,
  measure text,
  value numeric,
  unit text,
  currency text,
  status text,
  quality_flag text,
  occurred_at timestamptz,
  known_at timestamptz,
  business_known_at timestamptz,
  business_known_source text,
  business_known_approval_ref text,
  version_seq integer,
  source_ref text,
  mapping_version text,
  cleaning_rule_version text,
  ingest_at timestamptz
)
LANGUAGE sql
STABLE
AS $$
  SELECT f.tenant_id, f.entity_keys, f.time_bucket, f.measure, f.value, f.unit,
         f.currency, f.status, f.quality_flag, f.occurred_at, f.known_at,
         f.business_known_at, f.business_known_source, f.business_known_approval_ref,
         f.version_seq, f.source_ref, f.mapping_version, f.cleaning_rule_version, f.ingest_at
  FROM fact_demand f
  WHERE COALESCE(f.business_known_at, f.known_at) <= p_as_of
    AND f.version_seq = (
      SELECT MAX(f2.version_seq)
      FROM fact_demand f2
      WHERE f2.tenant_id = f.tenant_id
        AND f2.entity_keys = f.entity_keys
        AND f2.time_bucket = f.time_bucket
        AND f2.measure = f.measure
        AND COALESCE(f2.business_known_at, f2.known_at) <= p_as_of
    )
$$;

-- ---------- v_event_asof：事件（为 G06/G07 事件可知时间预留，SDD规格 §数据契约） ----------
CREATE OR REPLACE FUNCTION v_event_asof(p_as_of timestamptz)
RETURNS TABLE (
  tenant_id uuid,
  entity_keys jsonb,
  time_bucket timestamptz,
  measure text,
  value numeric,
  unit text,
  currency text,
  status text,
  quality_flag text,
  occurred_at timestamptz,
  known_at timestamptz,
  business_known_at timestamptz,
  business_known_source text,
  business_known_approval_ref text,
  version_seq integer,
  source_ref text,
  mapping_version text,
  cleaning_rule_version text,
  ingest_at timestamptz
)
LANGUAGE sql
STABLE
AS $$
  SELECT f.tenant_id, f.entity_keys, f.time_bucket, f.measure, f.value, f.unit,
         f.currency, f.status, f.quality_flag, f.occurred_at, f.known_at,
         f.business_known_at, f.business_known_source, f.business_known_approval_ref,
         f.version_seq, f.source_ref, f.mapping_version, f.cleaning_rule_version, f.ingest_at
  FROM fact_demand f
  WHERE COALESCE(f.business_known_at, f.known_at) <= p_as_of
    AND f.version_seq = (
      SELECT MAX(f2.version_seq)
      FROM fact_demand f2
      WHERE f2.tenant_id = f.tenant_id
        AND f2.entity_keys = f.entity_keys
        AND f2.time_bucket = f.time_bucket
        AND f2.measure = f.measure
        AND COALESCE(f2.business_known_at, f2.known_at) <= p_as_of
    )
$$;

-- ---------- v_actual_asof：实际值（为 G12–G15 三口径预留，SDD规格 §数据契约） ----------
CREATE OR REPLACE FUNCTION v_actual_asof(p_as_of timestamptz)
RETURNS TABLE (
  tenant_id uuid,
  entity_keys jsonb,
  time_bucket timestamptz,
  measure text,
  value numeric,
  unit text,
  currency text,
  status text,
  quality_flag text,
  occurred_at timestamptz,
  known_at timestamptz,
  business_known_at timestamptz,
  business_known_source text,
  business_known_approval_ref text,
  version_seq integer,
  source_ref text,
  mapping_version text,
  cleaning_rule_version text,
  ingest_at timestamptz
)
LANGUAGE sql
STABLE
AS $$
  SELECT f.tenant_id, f.entity_keys, f.time_bucket, f.measure, f.value, f.unit,
         f.currency, f.status, f.quality_flag, f.occurred_at, f.known_at,
         f.business_known_at, f.business_known_source, f.business_known_approval_ref,
         f.version_seq, f.source_ref, f.mapping_version, f.cleaning_rule_version, f.ingest_at
  FROM fact_demand f
  WHERE COALESCE(f.business_known_at, f.known_at) <= p_as_of
    AND f.version_seq = (
      SELECT MAX(f2.version_seq)
      FROM fact_demand f2
      WHERE f2.tenant_id = f.tenant_id
        AND f2.entity_keys = f.entity_keys
        AND f2.time_bucket = f.time_bucket
        AND f2.measure = f.measure
        AND COALESCE(f2.business_known_at, f2.known_at) <= p_as_of
    )
$$;

-- ---------- RLS：asof_guard（施工图纸 §3.2.2，口径同 T03 knowledge_time） ----------
-- current_setting('app.as_of', true) 未设置时返回 NULL -> 判定为 NULL -> 行不可见（fail-closed）。
-- 超级用户/BYPASSRLS 角色绕过 RLS；裸查拦截由非特权角色验证（见 tests/test_migrations_db.py）。
ALTER TABLE fact_demand ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS asof_guard ON fact_demand;
CREATE POLICY asof_guard ON fact_demand FOR SELECT
  USING (
    COALESCE(business_known_at, known_at) <= current_setting('app.as_of', true)::timestamptz
  );
