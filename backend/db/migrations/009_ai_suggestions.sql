-- SDD-M2-AI-SPEC-009 / VERIFY：AI 建议箱三表 + 业务表 audit_ref + 三凭据授权（承重墙物理落点）。
-- DDL 权威来源：施工图纸 §10.3（三表 DDL / 双向引用）、§10.4（契约 CHECK / 状态轨迹 CHECK）、
-- §10.5.1 权限矩阵、§10.5.2 授权 DDL、§10.5.3 四红线 REVOKE、§10.6.2 驳回回流。
-- 幂等：CREATE ... IF NOT EXISTS + DO $$ 条件补建 + GRANT/REVOKE 可重复执行。
-- 说明：当前 M1 业务表为扁平骨架（顶层 public），§8/§9 的 std/meta/dm 全量 DDL 尚未落库；
--       下列业务表为“审计锚点”最小骨架，仅承载 audit_ref 与红线列，供外键/列级授权验证，
--       将来真实企业 DDL 落库时以 IF NOT EXISTS 共存，不覆盖真实列。

-- ── schema 与业务表审计锚点 ──────────────────────────────────────────────────
CREATE SCHEMA IF NOT EXISTS meta;
CREATE SCHEMA IF NOT EXISTS std;
CREATE SCHEMA IF NOT EXISTS dm;

CREATE TABLE IF NOT EXISTS std.event (
  tenant_id uuid NOT NULL,
  event_id uuid PRIMARY KEY,
  audit_ref text,
  known_at timestamptz,
  ingest_at timestamptz,
  business_known_at timestamptz,
  business_known_source text,
  business_known_approval_ref text,
  derived_category text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS meta.feature_claim (
  tenant_id uuid NOT NULL,
  claim_id uuid PRIMARY KEY,
  audit_ref text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS meta.group_factor_template (
  tenant_id uuid NOT NULL,
  template_id uuid PRIMARY KEY,
  audit_ref text,
  gate_result text,
  verdict text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS meta.feature_registry (
  tenant_id uuid NOT NULL,
  feature_id uuid PRIMARY KEY,
  evidence_grade text,
  evidence_ref text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS meta.evaluation_gate (
  tenant_id uuid NOT NULL,
  gate_id uuid PRIMARY KEY,
  gate_result text,
  verdict text,
  published_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS dm.attribution_card (
  tenant_id uuid NOT NULL,
  card_id uuid PRIMARY KEY,
  audit_ref text,
  evidence_grade text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS dm.diagnosis (
  tenant_id uuid NOT NULL,
  diagnosis_id uuid PRIMARY KEY,
  audit_ref text,
  evidence_grade text,
  created_at timestamptz NOT NULL DEFAULT now()
);

-- 已存在的真实表缺 audit_ref 时补列（可空补列，避免历史行被 NOT NULL 阻断）。
DO $$
DECLARE tbl text;
BEGIN
  FOREACH tbl IN ARRAY ARRAY[
    'std.event', 'meta.feature_claim', 'meta.group_factor_template',
    'dm.attribution_card', 'dm.diagnosis'
  ] LOOP
    IF to_regclass(tbl) IS NOT NULL AND NOT EXISTS (
      SELECT 1 FROM information_schema.columns
      WHERE table_schema = split_part(tbl, '.', 1)
        AND table_name = split_part(tbl, '.', 2)
        AND column_name = 'audit_ref'
    ) THEN
      EXECUTE format('ALTER TABLE %s ADD COLUMN audit_ref text', tbl);
    END IF;
  END LOOP;
END $$;

-- ── 三张 AI 表（§10.3.2 / 10.3.3 / 10.3.4）────────────────────────────────────
CREATE TABLE IF NOT EXISTS meta.ai_suggestion (
  suggestion_id           uuid          PRIMARY KEY,
  tenant_id               uuid          NOT NULL,
  suggestion_type         text          NOT NULL,
  payload                 jsonb         NOT NULL,
  source_refs             jsonb         NOT NULL DEFAULT '[]'::jsonb,
  evidence_refs           jsonb         NOT NULL DEFAULT '[]'::jsonb,
  model_version           text          NOT NULL,
  model_provider          text          NOT NULL,
  prompt_template_version text          NOT NULL,
  confidence              numeric       NOT NULL,
  urgency                 text          NOT NULL,
  idempotency_key         text          NOT NULL,
  generated_by            text          NOT NULL,
  state                   text          NOT NULL DEFAULT 'PENDING',
  review_by               text,
  review_at               timestamptz,
  review_reason           text,
  review_evidence_ref     text,
  reject_reason_code      text,
  reject_reason_text      text,
  revoke_reason           text,
  business_ref            text,
  business_table          text,
  audit_ref               text          GENERATED ALWAYS AS (suggestion_id::text) STORED,
  insufficient_evidence   boolean       NOT NULL DEFAULT false,
  created_at              timestamptz   NOT NULL DEFAULT now(),
  updated_at              timestamptz   NOT NULL DEFAULT now(),

  CONSTRAINT uq_suggestion_idem UNIQUE (tenant_id, idempotency_key),
  -- audit_ref 为 text（= suggestion_id::text），业务表 audit_ref 外键指向本列；
  -- 施工图纸 §10.3.5 写作引用 suggestion_id，PG 要求类型一致，故以唯一 text 锚点等价实现。
  CONSTRAINT uq_suggestion_audit UNIQUE (audit_ref),
  CONSTRAINT ck_suggestion_type CHECK (
      suggestion_type IN ('EVENT_EXTRACT','FACTOR_CANDIDATE',
                          'ATTRIBUTION_DRAFT','DIAGNOSIS_CANDIDATE')),
  CONSTRAINT ck_suggestion_state CHECK (
      state IN ('PENDING','CONFIRMED','MODIFIED_CONFIRMED','REJECTED','REVOKED')),
  CONSTRAINT ck_suggestion_confidence CHECK (confidence >= 0 AND confidence <= 1),
  CONSTRAINT ck_suggestion_urgency CHECK (urgency IN ('P0','P1','P2','P3')),
  CONSTRAINT ck_confirm_contract CHECK (
      state NOT IN ('CONFIRMED','MODIFIED_CONFIRMED')
      OR (
        review_by           IS NOT NULL
        AND review_at       IS NOT NULL
        AND review_reason   IS NOT NULL AND btrim(review_reason) <> ''
        AND review_evidence_ref IS NOT NULL AND btrim(review_evidence_ref) <> ''
        AND business_ref    IS NOT NULL AND btrim(business_ref) <> ''
        AND business_table  IS NOT NULL AND btrim(business_table) <> ''
      )),
  CONSTRAINT ck_reject_contract CHECK (
      state <> 'REJECTED'
      OR (
        reject_reason_code IS NOT NULL
        AND reject_reason_text IS NOT NULL AND btrim(reject_reason_text) <> ''
      )),
  CONSTRAINT ck_revoke_contract CHECK (
      state <> 'REVOKED'
      OR (revoke_reason IS NOT NULL AND btrim(revoke_reason) <> '')),
  CONSTRAINT ck_insufficient_payload CHECK (
      insufficient_evidence = false
      OR jsonb_typeof(payload -> 'numeric_candidates') IS NULL)
);

-- 半初始化自愈：表已存在但唯一锚点缺失时补建（供 audit_ref 外键引用）。
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'uq_suggestion_audit' AND conrelid = 'meta.ai_suggestion'::regclass
  ) THEN
    ALTER TABLE meta.ai_suggestion ADD CONSTRAINT uq_suggestion_audit UNIQUE (audit_ref);
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_suggestion_queue ON meta.ai_suggestion
  (tenant_id, state, urgency, created_at);
CREATE INDEX IF NOT EXISTS idx_suggestion_audit ON meta.ai_suggestion
  (tenant_id, audit_ref);
CREATE INDEX IF NOT EXISTS idx_suggestion_type ON meta.ai_suggestion
  (tenant_id, suggestion_type, state);

ALTER TABLE meta.ai_suggestion ENABLE ROW LEVEL SECURITY;
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_policy
    WHERE polname = 'p_ai_suggestion_tenant'
      AND polrelid = 'meta.ai_suggestion'::regclass
  ) THEN
    CREATE POLICY p_ai_suggestion_tenant ON meta.ai_suggestion
      USING (tenant_id = current_setting('app.tenant_id')::uuid);
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS meta.ai_suggestion_event (
  event_id       uuid          PRIMARY KEY,
  tenant_id      uuid          NOT NULL,
  suggestion_id  uuid          NOT NULL
                 REFERENCES meta.ai_suggestion(suggestion_id),
  action         text          NOT NULL,
  from_state     text,
  to_state       text          NOT NULL,
  actor          text          NOT NULL,
  actor_role     text          NOT NULL,
  reason         text,
  evidence_ref   text,
  business_ref   text,
  payload_before jsonb,
  payload_after  jsonb         NOT NULL,
  created_at     timestamptz   NOT NULL DEFAULT now(),

  CONSTRAINT ck_ai_event_action CHECK (
      action IN ('GENERATE','CONFIRM','MODIFY_CONFIRM','REJECT','REVOKE')),
  CONSTRAINT ck_ai_event_role CHECK (
      actor_role IN ('generator','reviewer','confirmer')),
  CONSTRAINT ck_ai_event_transition CHECK (
      (action = 'GENERATE'       AND from_state IS NULL    AND to_state = 'PENDING')
      OR (action = 'CONFIRM'      AND from_state = 'PENDING' AND to_state = 'CONFIRMED')
      OR (action = 'MODIFY_CONFIRM' AND from_state = 'PENDING' AND to_state = 'MODIFIED_CONFIRMED')
      OR (action = 'REJECT'       AND from_state = 'PENDING' AND to_state = 'REJECTED')
      OR (action = 'REVOKE'       AND from_state IN ('CONFIRMED','MODIFIED_CONFIRMED')
                                  AND to_state = 'REVOKED')
  )
);
CREATE INDEX IF NOT EXISTS idx_ai_event_suggestion ON meta.ai_suggestion_event
  (tenant_id, suggestion_id, created_at);

CREATE TABLE IF NOT EXISTS meta.ai_review_feedback (
  feedback_id        uuid          PRIMARY KEY,
  tenant_id          uuid          NOT NULL,
  suggestion_id      uuid          NOT NULL
                       REFERENCES meta.ai_suggestion(suggestion_id),
  suggestion_type    text          NOT NULL,
  reject_reason_code text          NOT NULL,
  reject_reason_text text          NOT NULL,
  payload_digest     text          NOT NULL,
  source_refs        jsonb         NOT NULL DEFAULT '[]'::jsonb,
  review_by          text          NOT NULL,
  created_at         timestamptz   NOT NULL DEFAULT now(),

  CONSTRAINT ck_feedback_code CHECK (
      reject_reason_code IN (
        'SOURCE_UNRELIABLE','SEMANTIC_MISMATCH','SUSPECT_POST_HOC',
        'GRAIN_MISMATCH','INSUFFICIENT_EVIDENCE','DUPLICATE','OTHER'))
);
CREATE INDEX IF NOT EXISTS idx_feedback_context ON meta.ai_review_feedback
  (tenant_id, suggestion_type, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_feedback_digest ON meta.ai_review_feedback
  (tenant_id, payload_digest);

-- ── 双向引用：audit_ref 外键（§10.3.5，决策 87）─────────────────────────────────
DO $$
DECLARE fk record;
BEGIN
  FOR fk IN
    SELECT * FROM (VALUES
      ('fk_event_audit', 'std.event'),
      ('fk_claim_audit', 'meta.feature_claim'),
      ('fk_gtemplate_audit', 'meta.group_factor_template'),
      ('fk_attrib_audit', 'dm.attribution_card'),
      ('fk_diag_audit', 'dm.diagnosis')
    ) AS v(conname, tbl)
  LOOP
    IF to_regclass(fk.tbl) IS NOT NULL AND NOT EXISTS (
      SELECT 1 FROM pg_constraint
      WHERE conname = fk.conname AND conrelid = fk.tbl::regclass
    ) THEN
      EXECUTE format(
        'ALTER TABLE %s ADD CONSTRAINT %I FOREIGN KEY (audit_ref) '
        'REFERENCES meta.ai_suggestion(audit_ref)', fk.tbl, fk.conname);
    END IF;
  END LOOP;
END $$;

-- ── 三凭据角色（决策 85：物理分离）─────────────────────────────────────────────
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'role_ai_generator') THEN
    CREATE ROLE role_ai_generator NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'role_ai_reviewer') THEN
    CREATE ROLE role_ai_reviewer NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'role_ai_confirmer') THEN
    CREATE ROLE role_ai_confirmer NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'role_ai_auditor') THEN
    CREATE ROLE role_ai_auditor NOLOGIN;
  END IF;
END $$;

-- 角色需要 schema USAGE 才能触达表级授权（表级仍默认拒绝，USAGE 不构成写权限）。
GRANT USAGE ON SCHEMA meta, std, dm TO
  role_ai_generator, role_ai_reviewer, role_ai_confirmer, role_ai_auditor;

-- ── 授权矩阵（§10.5.2）：显式 REVOKE FROM 三角色，默认拒绝不可作为证据 ──────────
REVOKE ALL ON meta.ai_suggestion FROM role_ai_generator, role_ai_reviewer, role_ai_confirmer, role_ai_auditor;
GRANT INSERT (tenant_id, suggestion_type, payload, source_refs, evidence_refs,
              model_version, model_provider, prompt_template_version,
              confidence, urgency, idempotency_key, generated_by,
              insufficient_evidence)
  ON meta.ai_suggestion TO role_ai_generator;
GRANT SELECT ON meta.ai_suggestion TO role_ai_generator;
GRANT SELECT ON meta.ai_suggestion TO role_ai_reviewer;
GRANT SELECT ON meta.ai_suggestion TO role_ai_confirmer;
GRANT SELECT ON meta.ai_suggestion TO role_ai_auditor;
REVOKE ALL ON meta.ai_suggestion_event FROM role_ai_generator, role_ai_reviewer, role_ai_auditor;
GRANT INSERT ON meta.ai_suggestion_event TO role_ai_confirmer;
GRANT SELECT ON meta.ai_suggestion_event TO role_ai_confirmer, role_ai_auditor;
REVOKE ALL ON meta.ai_review_feedback FROM role_ai_generator, role_ai_confirmer;
GRANT INSERT (tenant_id, suggestion_id, suggestion_type, reject_reason_code,
              reject_reason_text, payload_digest, source_refs, review_by)
  ON meta.ai_review_feedback TO role_ai_reviewer;
GRANT SELECT ON meta.ai_review_feedback TO role_ai_reviewer, role_ai_confirmer, role_ai_auditor;
GRANT SELECT ON meta.ai_suggestion TO role_ai_confirmer;

REVOKE ALL ON std.event FROM role_ai_generator, role_ai_reviewer, role_ai_auditor;
REVOKE ALL ON meta.feature_claim FROM role_ai_generator, role_ai_reviewer, role_ai_auditor;
REVOKE ALL ON dm.attribution_card FROM role_ai_generator, role_ai_reviewer, role_ai_auditor;
REVOKE ALL ON dm.diagnosis FROM role_ai_generator, role_ai_reviewer, role_ai_auditor;
REVOKE ALL ON meta.group_factor_template FROM role_ai_generator, role_ai_reviewer, role_ai_auditor;
GRANT INSERT (audit_ref) ON std.event TO role_ai_confirmer;
GRANT INSERT (audit_ref) ON meta.feature_claim TO role_ai_confirmer;
GRANT INSERT (audit_ref) ON dm.attribution_card TO role_ai_confirmer;
GRANT INSERT (audit_ref) ON dm.diagnosis TO role_ai_confirmer;
GRANT INSERT (audit_ref) ON meta.group_factor_template TO role_ai_confirmer;

-- 【物理强制】四红线：时间判定 / 证据等级 / 门禁列对三凭据一律 REVOKE。
REVOKE UPDATE (known_at, ingest_at, business_known_at,
               business_known_source, business_known_approval_ref)
  ON std.event FROM role_ai_generator, role_ai_reviewer, role_ai_confirmer;
REVOKE UPDATE (evidence_grade, evidence_ref)
  ON meta.feature_registry FROM role_ai_generator, role_ai_reviewer, role_ai_confirmer;
REVOKE UPDATE (gate_result, verdict, published_at)
  ON meta.evaluation_gate FROM role_ai_generator, role_ai_reviewer, role_ai_confirmer;
REVOKE UPDATE (gate_result, verdict)
  ON meta.group_factor_template FROM role_ai_generator, role_ai_reviewer, role_ai_confirmer;
REVOKE UPDATE (evidence_grade)
  ON dm.attribution_card FROM role_ai_generator, role_ai_reviewer, role_ai_confirmer;
REVOKE UPDATE (evidence_grade)
  ON dm.diagnosis FROM role_ai_generator, role_ai_reviewer, role_ai_confirmer;
REVOKE ALL ON meta.evaluation_gate FROM role_ai_generator, role_ai_reviewer, role_ai_confirmer;
