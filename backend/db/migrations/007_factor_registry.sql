-- SDD规格-M2-因子 / 因子子闸3：因子池 + 认领 + 特征集血缘 + 群模板（W1/W6/W8 因子域落点）。
-- DDL 权威来源：施工图纸 §8.2（五张表 + 视图）、§8.3（入场券双层校验）、
--               §8.6.1（ingest_at 物理禁用）、§8.6.2（人工假设物理过滤）、
--               §8.14.2（群模板三表 + 唯一部分索引 + 确认即契约）。
-- 幂等：CREATE SCHEMA/TABLE IF NOT EXISTS + CREATE OR REPLACE + DROP POLICY IF EXISTS
--       + DO 块条件补建；重复执行零报错、对象不增。
-- 注意：本脚本不依赖 001/002/004/005，可独立在空库执行；与 004 共存无对象名冲突。

CREATE SCHEMA IF NOT EXISTS meta;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'role_feature_admin') THEN
    CREATE ROLE role_feature_admin NOLOGIN;
  END IF;
END $$;

-- ---------- §8.2.1 因子注册表（META） ----------
CREATE TABLE IF NOT EXISTS feature_registry (
  feature_id            uuid          PRIMARY KEY,
  tenant_id             uuid          NOT NULL,
  semantic_name         text          NOT NULL,
  display_name          text          NOT NULL,
  definition            text          NOT NULL,
  source_system         text          NOT NULL,
  source_ref            text          NOT NULL,
  grain                 text          NOT NULL,
  unit                  text          NOT NULL,
  known_at_strategy     text          NOT NULL,
  coverage              numeric       NOT NULL,
  coverage_sample_n     integer       NOT NULL,
  evidence_grade        text          NOT NULL,
  evidence_ref          text,
  version               text          NOT NULL,
  status                text          NOT NULL,
  plugin_ref            text          NOT NULL,
  value_domain          jsonb         NOT NULL DEFAULT '{}'::jsonb,
  owner_role            text          NOT NULL,
  business_known_approval_ref text,
  created_by            text          NOT NULL,
  created_at            timestamptz   NOT NULL,
  updated_at            timestamptz   NOT NULL,
  -- 生成列：§8.6.2 决策 71 的存储层派生，任何写入路径不可指定。
  -- 与 v_prediction_feature 视图双层强制"人工假设/非启用因子不进预测输入"。
  prediction_input_eligible boolean GENERATED ALWAYS AS (
    evidence_grade <> '人工假设' AND status = '启用'
  ) STORED,
  CONSTRAINT uq_feature_semver UNIQUE (tenant_id, semantic_name, version),
  CONSTRAINT ck_feature_grain CHECK (
    grain IN ('SKU','SKU×仓','品类','仓','日','周','SKU×周','仓×周')),
  CONSTRAINT ck_feature_coverage CHECK (coverage >= 0 AND coverage <= 1),
  CONSTRAINT ck_feature_sample CHECK (coverage_sample_n >= 30),
  CONSTRAINT ck_feature_grade CHECK (evidence_grade IN ('实证','品类默认','人工假设')),
  CONSTRAINT ck_feature_status CHECK (status IN ('草稿','待确认','启用','停用','驳回')),
  CONSTRAINT ck_feature_strategy CHECK (
    known_at_strategy IN ('event_time','first_ingest','business_declared')),
  CONSTRAINT ck_feature_no_ingest_strategy CHECK (
    known_at_strategy <> 'ingest_at'),
  CONSTRAINT ck_feature_evidence_ref CHECK (
    evidence_grade <> '实证' OR evidence_ref IS NOT NULL),
  -- §8.3.2 HYPOTHESIS_REF_FORBIDDEN 的存储层同款强制（决策 69 双层）。
  CONSTRAINT ck_feature_hypothesis_no_ref CHECK (
    evidence_grade <> '人工假设' OR evidence_ref IS NULL),
  CONSTRAINT ck_feature_biz_approval CHECK (
    (known_at_strategy = 'business_declared') = (business_known_approval_ref IS NOT NULL)),
  CONSTRAINT ck_feature_version_format CHECK (
    version ~ '^[0-9]+\.[0-9]+\.[0-9]+$')
);
CREATE INDEX IF NOT EXISTS idx_feature_lookup ON feature_registry
  (tenant_id, semantic_name, status, version);
CREATE INDEX IF NOT EXISTS idx_feature_source ON feature_registry (tenant_id, source_ref);

-- 半初始化自愈：生成列与物理强制约束缺失时条件补建（幂等）。
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                 WHERE table_name = 'feature_registry'
                   AND column_name = 'prediction_input_eligible') THEN
    ALTER TABLE feature_registry ADD COLUMN prediction_input_eligible boolean
      GENERATED ALWAYS AS (evidence_grade <> '人工假设' AND status = '启用') STORED;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                 WHERE conname = 'ck_feature_no_ingest_strategy'
                   AND conrelid = 'feature_registry'::regclass) THEN
    ALTER TABLE feature_registry ADD CONSTRAINT ck_feature_no_ingest_strategy
      CHECK (known_at_strategy <> 'ingest_at');
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                 WHERE conname = 'ck_feature_evidence_ref'
                   AND conrelid = 'feature_registry'::regclass) THEN
    ALTER TABLE feature_registry ADD CONSTRAINT ck_feature_evidence_ref
      CHECK (evidence_grade <> '实证' OR evidence_ref IS NOT NULL);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                 WHERE conname = 'ck_feature_hypothesis_no_ref'
                   AND conrelid = 'feature_registry'::regclass) THEN
    ALTER TABLE feature_registry ADD CONSTRAINT ck_feature_hypothesis_no_ref
      CHECK (evidence_grade <> '人工假设' OR evidence_ref IS NULL);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                 WHERE conname = 'ck_feature_biz_approval'
                   AND conrelid = 'feature_registry'::regclass) THEN
    ALTER TABLE feature_registry ADD CONSTRAINT ck_feature_biz_approval
      CHECK ((known_at_strategy = 'business_declared')
             = (business_known_approval_ref IS NOT NULL));
  END IF;
END $$;

-- ---------- §8.2.2 因子生命周期事件（append-only） ----------
CREATE TABLE IF NOT EXISTS feature_registry_event (
  event_id       uuid          PRIMARY KEY,
  tenant_id      uuid          NOT NULL,
  feature_id     uuid          NOT NULL,
  action         text          NOT NULL,
  from_status    text,
  to_status      text          NOT NULL,
  actor          text          NOT NULL,
  actor_role     text          NOT NULL,
  reason         text,
  confirmation_ref text,
  payload_before jsonb,
  payload_after  jsonb         NOT NULL,
  created_at     timestamptz   NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_feature_event_feature ON feature_registry_event
  (tenant_id, feature_id, created_at);
GRANT INSERT, SELECT ON feature_registry_event TO role_feature_admin;

-- ---------- §8.2.3 认领单 ----------
CREATE TABLE IF NOT EXISTS feature_claim (
  claim_id          uuid          PRIMARY KEY,
  tenant_id         uuid          NOT NULL,
  ods_batch_id      text          NOT NULL,
  ods_object        text          NOT NULL,
  ods_field         text          NOT NULL,
  claimant          text          NOT NULL,
  claimed_at        timestamptz   NOT NULL,
  metadata_payload  jsonb         NOT NULL,
  ai_suggestion     jsonb,
  suggestion_state  text          NOT NULL,
  reject_reason_code text,
  reject_reason_text text,
  confirmation_ref  text,
  status            text          NOT NULL,
  result_feature_id uuid,
  audit_ref         text,
  created_at        timestamptz   NOT NULL,
  CONSTRAINT ck_claim_status CHECK (
    status IN ('草稿','待确认','已注册','已驳回')),
  CONSTRAINT ck_claim_reject CHECK (
    status <> '已驳回' OR (reject_reason_code IS NOT NULL AND reject_reason_text IS NOT NULL)),
  CONSTRAINT ck_claim_confirm CHECK (
    status <> '已注册' OR confirmation_ref IS NOT NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_claim_field ON feature_claim
  (tenant_id, ods_batch_id, ods_object, ods_field, status)
  WHERE status IN ('草稿','待确认');

-- ---------- §8.2.4 因子物化值（DWD）+ 强制 as_of ----------
CREATE TABLE IF NOT EXISTS feature_value (
  tenant_id          uuid          NOT NULL,
  feature_id         uuid          NOT NULL,
  feature_version    text          NOT NULL,
  entity_keys        jsonb         NOT NULL,
  time_bucket        timestamptz   NOT NULL,
  value              numeric,
  occurred_at        timestamptz   NOT NULL,
  known_at           timestamptz   NOT NULL,
  business_known_at  timestamptz,
  business_known_approval_ref text,
  quality_flag       text          NOT NULL,
  plugin_run_id      uuid          NOT NULL,
  computed_at        timestamptz   NOT NULL,
  PRIMARY KEY (tenant_id, feature_id, feature_version,
               entity_keys, time_bucket, known_at),
  CONSTRAINT ck_fv_quality CHECK (quality_flag IN ('实测','派生','估算','填补')),
  CONSTRAINT ck_fv_biz_approval CHECK (
    (business_known_at IS NULL) = (business_known_approval_ref IS NULL)),
  CONSTRAINT ck_fv_biz_order CHECK (
    business_known_at IS NULL OR business_known_at <= known_at)
);
ALTER TABLE feature_value ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS feature_asof_guard ON feature_value;
CREATE POLICY feature_asof_guard ON feature_value FOR SELECT
  USING (known_at <= current_setting('app.as_of', true)::timestamptz);

-- ---------- §8.2.5 特征集版本与成员（血缘展开锚点） ----------
CREATE TABLE IF NOT EXISTS feature_set_version (
  feature_set_id uuid        PRIMARY KEY,
  tenant_id      uuid        NOT NULL,
  version        text        NOT NULL,
  snapshot_id    uuid        NOT NULL,
  created_at     timestamptz NOT NULL,
  CONSTRAINT uq_feature_set_version UNIQUE (tenant_id, version)
);
CREATE TABLE IF NOT EXISTS feature_set_member (
  feature_set_id uuid        NOT NULL REFERENCES feature_set_version(feature_set_id),
  feature_id     uuid        NOT NULL,
  feature_version text       NOT NULL,
  evidence_grade text        NOT NULL,
  known_at_strategy text     NOT NULL,
  claim_id       uuid,
  inherit_ref    text,
  PRIMARY KEY (feature_set_id, feature_id, feature_version),
  CONSTRAINT ck_fsm_grade CHECK (
    evidence_grade IN ('实证','品类默认','人工假设'))
);
CREATE INDEX IF NOT EXISTS idx_fsm_claim ON feature_set_member (claim_id);

-- 人工假设级成员物理过滤：可注册可查询，但 0 条进预测输入（决策 71）。
CREATE OR REPLACE VIEW v_prediction_feature AS
  SELECT m.* FROM feature_set_member m
  JOIN feature_registry r
    ON r.feature_id = m.feature_id AND r.version = m.feature_version
  WHERE r.status = '启用' AND r.evidence_grade <> '人工假设';

-- 两参数表函数：无默认值，缺 as_of 由网关返回 LEAK_GUARD_VIOLATION；
-- 非特权角色同时受 RLS 截断，超级用户仅靠函数 WHERE 截断。
-- 放在 feature_set_member 之后，避免 SQL 函数体在建表前被解析。
CREATE OR REPLACE FUNCTION v_feature_asof(p_as_of timestamptz, p_feature_set_id uuid)
RETURNS TABLE (feature_id uuid, entity_keys jsonb, time_bucket timestamptz,
               value numeric, known_at timestamptz) AS $$
  SELECT v.feature_id, v.entity_keys, v.time_bucket, v.value, v.known_at
  FROM feature_value v
  JOIN feature_set_member m
    ON m.feature_id = v.feature_id AND m.feature_version = v.feature_version
  WHERE m.feature_set_id = p_feature_set_id
    AND v.known_at <= p_as_of
    AND v.business_known_at IS NULL
$$ LANGUAGE sql STABLE;

-- ---------- §8.14.2 群模板三表 ----------
CREATE TABLE IF NOT EXISTS meta.demand_group (
  group_id        uuid        PRIMARY KEY,
  tenant_id       uuid        NOT NULL,
  category_key    text        NOT NULL,
  profile_version text        NOT NULL,
  cluster_center  jsonb       NOT NULL,
  member_count    integer     NOT NULL CHECK (member_count > 0),
  created_at      timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT uq_demand_group_version UNIQUE (tenant_id, profile_version, group_id)
);

CREATE TABLE IF NOT EXISTS meta.group_factor_template (
  template_id     uuid        PRIMARY KEY,
  tenant_id       uuid        NOT NULL,
  group_id        uuid        NOT NULL REFERENCES meta.demand_group(group_id),
  category_key    text        NOT NULL,
  version         text        NOT NULL,
  feature_set_id  uuid,
  factor_members  jsonb       NOT NULL,
  status          text        NOT NULL DEFAULT '草稿',
  evidence_grade  text        NOT NULL,
  reviewer        text,
  reviewed_at     timestamptz,
  audit_ref       text,
  supersedes_id   uuid,
  created_at      timestamptz NOT NULL DEFAULT now(),
  updated_at      timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT uq_gtemplate_version UNIQUE (tenant_id, group_id, version),
  CONSTRAINT fk_gtemplate_supersedes FOREIGN KEY (supersedes_id)
    REFERENCES meta.group_factor_template(template_id),
  CONSTRAINT ck_gtemplate_status CHECK (status IN ('草稿','待审','生效','失效')),
  CONSTRAINT ck_gtemplate_grade CHECK (evidence_grade IN ('实证','品类默认','人工假设')),
  CONSTRAINT ck_gtemplate_members CHECK (
    jsonb_typeof(factor_members) = 'array' AND jsonb_array_length(factor_members) > 0),
  CONSTRAINT ck_gtemplate_effective CHECK (
    status <> '生效' OR (
      reviewer IS NOT NULL AND reviewed_at IS NOT NULL
      AND audit_ref IS NOT NULL AND btrim(audit_ref) <> ''))
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_gtemplate_one_active
  ON meta.group_factor_template (tenant_id, group_id) WHERE status = '生效';
CREATE INDEX IF NOT EXISTS idx_gtemplate_group
  ON meta.group_factor_template (tenant_id, group_id, status);

CREATE TABLE IF NOT EXISTS meta.group_sku_binding (
  tenant_id       uuid        NOT NULL,
  sku_key         text        NOT NULL,
  group_id        uuid        NOT NULL REFERENCES meta.demand_group(group_id),
  template_id     uuid        NOT NULL REFERENCES meta.group_factor_template(template_id),
  profile_version text        NOT NULL,
  deviation_score numeric,
  outlier_flag    boolean     NOT NULL DEFAULT false,
  outlier_reason  text,
  detected_at     timestamptz,
  inherited_at    timestamptz NOT NULL DEFAULT now(),
  review_state    text        NOT NULL DEFAULT '继承',
  PRIMARY KEY (tenant_id, sku_key),
  CONSTRAINT ck_gsb_review CHECK (
    review_state IN ('继承','标红待单独确认','已单独确认'))
);
CREATE INDEX IF NOT EXISTS idx_gsb_outlier
  ON meta.group_sku_binding (tenant_id, group_id, outlier_flag);

ALTER TABLE meta.group_factor_template ENABLE ROW LEVEL SECURITY;
ALTER TABLE meta.group_sku_binding ENABLE ROW LEVEL SECURITY;

-- append-only：因子事件不可 UPDATE / DELETE（与第四类账同款纪律）。
CREATE OR REPLACE FUNCTION sft_m2_append_only_guard() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'M2 append-only: % 的 UPDATE/DELETE 被拒绝', TG_TABLE_NAME;
END;
$$ LANGUAGE plpgsql;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_trigger
                 WHERE tgname = 'trg_feature_registry_event_append_only'
                   AND tgrelid = 'feature_registry_event'::regclass) THEN
    CREATE TRIGGER trg_feature_registry_event_append_only
      BEFORE UPDATE OR DELETE ON feature_registry_event
      FOR EACH ROW EXECUTE FUNCTION sft_m2_append_only_guard();
  END IF;
END $$;

COMMENT ON COLUMN feature_registry.prediction_input_eligible IS
  'SDD规格-M2-因子/决策71：由 evidence_grade 与 status 派生的生成列，无人工写入通道';
COMMENT ON VIEW v_prediction_feature IS
  'SDD规格-M2-因子/§8.6.2：人工假设与非启用因子物理过滤，预测输入 0 条';
COMMENT ON POLICY feature_asof_guard ON feature_value IS
  'SDD规格-M2-因子/§8.2.4：current_setting 未设置返回 NULL，裸查 fail-closed';
COMMENT ON INDEX meta.uq_gtemplate_one_active IS
  'SDD规格-M2-因子/§8.14.4：每群同一时刻最多一个生效模板，物理强制';
