-- SDD-T04-SPEC-004 / VERIFY-11/12：实验 + 解释 + 门禁拒绝日志（W4/W5/W6/W8 物理落点）。
-- DDL 权威来源：施工图纸 §4.3（forecast_run / forecast_point / explanation）、
-- §6.6 决策 54（复合外键 + RESTRICT + NOT NULL + 同批次事务）、
-- §11.6（实验 append-only）、§13.1（失败实验入档）、§13.3（解释冻结外键）。
-- 幂等：CREATE TABLE IF NOT EXISTS + 约束 / 触发器条件补建；重复执行零报错、对象不增。

-- 前置父表（如未由其他任务创建）：解释冻结外键必须指向真实存在的运行与预测点。
CREATE TABLE IF NOT EXISTS forecast_run (
  tenant_id     uuid        NOT NULL,
  run_id        uuid        PRIMARY KEY,
  model_version text        NOT NULL,
  snapshot_id   uuid        NOT NULL,
  as_of         timestamptz NOT NULL,
  created_at    timestamptz NOT NULL,
  CONSTRAINT uq_forecast_run_frozen UNIQUE (model_version, snapshot_id)
);

CREATE TABLE IF NOT EXISTS forecast_point (
  tenant_id     uuid        NOT NULL,
  id            uuid        PRIMARY KEY,
  run_id        uuid        NOT NULL REFERENCES forecast_run(run_id) ON DELETE RESTRICT,
  entity_keys   jsonb       NOT NULL,
  time_bucket   timestamptz NOT NULL,
  horizon       integer     NOT NULL,
  value         numeric,
  q10           numeric,
  q50           numeric,
  q90           numeric,
  snapshot_id   uuid        NOT NULL,
  model_version text        NOT NULL,
  as_of         timestamptz NOT NULL,
  created_at    timestamptz NOT NULL
);

-- 半初始化自愈：父表已存在但缺列时补齐（可空补列，避免历史行被 NOT NULL 阻断）。
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                 WHERE table_name = 'forecast_run' AND column_name = 'tenant_id') THEN
    ALTER TABLE forecast_run ADD COLUMN tenant_id uuid;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                 WHERE table_name = 'forecast_run' AND column_name = 'as_of') THEN
    ALTER TABLE forecast_run ADD COLUMN as_of timestamptz;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                 WHERE table_name = 'forecast_point' AND column_name = 'as_of') THEN
    ALTER TABLE forecast_point ADD COLUMN as_of timestamptz;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                 WHERE conname = 'uq_forecast_run_frozen' AND conrelid = 'forecast_run'::regclass) THEN
    ALTER TABLE forecast_run ADD CONSTRAINT uq_forecast_run_frozen UNIQUE (model_version, snapshot_id);
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_forecast_point_run ON forecast_point (tenant_id, run_id, as_of);

-- 实验（append-only：创建后不可修改；失败实验入档不删除）。
CREATE TABLE IF NOT EXISTS experiment (
  tenant_id           uuid        NOT NULL,
  experiment_id       uuid        PRIMARY KEY,
  hypothesis          text        NOT NULL,
  protocol_ref        uuid        NOT NULL,
  protocol_frozen     boolean     NOT NULL DEFAULT false,
  primary_metric      text        NOT NULL,
  baseline_ref        text,
  candidate_refs      jsonb       NOT NULL DEFAULT '[]'::jsonb,
  snapshot_ref        uuid        NOT NULL,
  model_version       text        NOT NULL,
  as_of               timestamptz NOT NULL,
  n_comparisons       integer     NOT NULL CHECK (n_comparisons > 0),
  verdict             text        NOT NULL CHECK (
    verdict IN ('通过', '不通过', '证据不足')),
  evidence_grade      text        NOT NULL CHECK (
    evidence_grade IN ('实证', '品类默认', '人工假设', '证据不足')),
  evidence_ref        text,
  status              text        NOT NULL CHECK (
    status IN ('Created', 'Evaluated', 'ReleaseCandidate', 'Shadow', 'Published', 'Insufficient')),
  approval_ref        text,
  created_at          timestamptz NOT NULL,
  CONSTRAINT ck_experiment_evidence_ref CHECK (
    evidence_grade <> '实证' OR evidence_ref IS NOT NULL),
  CONSTRAINT fk_experiment_frozen FOREIGN KEY (model_version, snapshot_ref)
    REFERENCES forecast_run(model_version, snapshot_id)
    ON UPDATE RESTRICT ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_experiment_tenant_asof ON experiment (tenant_id, as_of);

-- 解释：四层与预测同批次事务写入，复合外键 + NOT NULL + RESTRICT（决策 54/109）。
-- 第 4 层无识别条件时 content.has_numeric 必须为 false，物理禁止数字位。
CREATE TABLE IF NOT EXISTS explanation (
  explanation_id    uuid        PRIMARY KEY,
  tenant_id         uuid        NOT NULL,
  forecast_point_id uuid        NOT NULL REFERENCES forecast_point(id)
    ON UPDATE RESTRICT ON DELETE RESTRICT,
  run_id            uuid        NOT NULL REFERENCES forecast_run(run_id)
    ON UPDATE RESTRICT ON DELETE RESTRICT,
  model_version     text        NOT NULL,
  snapshot_id       uuid        NOT NULL,
  as_of             timestamptz NOT NULL,
  layer             integer     NOT NULL CHECK (layer BETWEEN 1 AND 4),
  content           jsonb       NOT NULL,
  evidence_level    text        NOT NULL CHECK (
    evidence_level IN ('恒等式', '模型归因', '观察性', '反事实', '证据不足')),
  evidence_grade    text        NOT NULL CHECK (
    evidence_grade IN ('实证', '品类默认', '人工假设', '证据不足')),
  frozen_at         timestamptz NOT NULL,
  created_at        timestamptz NOT NULL,
  CONSTRAINT fk_explanation_frozen FOREIGN KEY (model_version, snapshot_id)
    REFERENCES forecast_run(model_version, snapshot_id)
    ON UPDATE RESTRICT ON DELETE RESTRICT,
  CONSTRAINT ck_explanation_layer4_no_number CHECK (
    layer <> 4 OR evidence_level <> '证据不足'
    OR (content ->> 'has_numeric')::boolean = false)
);

CREATE INDEX IF NOT EXISTS idx_explanation_run_layer ON explanation (tenant_id, run_id, layer);

-- 门禁拒绝事件：单独计数告警，不当普通错误淹没（契约 #29）。append-only。
CREATE TABLE IF NOT EXISTS gate_reject_log (
  log_id        uuid        PRIMARY KEY,
  tenant_id     uuid        NOT NULL,
  code          text        NOT NULL,
  gate          text,
  entrypoint    text        NOT NULL CHECK (
    entrypoint IN ('ui', 'api', 'agent', 'script', 'direct_db', 'background_task')),
  experiment_id text,
  detail        jsonb       NOT NULL DEFAULT '{}'::jsonb,
  created_at    timestamptz NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_gate_reject_code_time ON gate_reject_log (tenant_id, code, created_at);

CREATE OR REPLACE FUNCTION sft_t04_append_only_guard() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'T04 append-only: % 的 UPDATE/DELETE 被拒绝', TG_TABLE_NAME;
END;
$$ LANGUAGE plpgsql;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_trigger
                 WHERE tgname = 'trg_gate_reject_append_only'
                   AND tgrelid = 'gate_reject_log'::regclass) THEN
    CREATE TRIGGER trg_gate_reject_append_only
      BEFORE UPDATE OR DELETE ON gate_reject_log
      FOR EACH ROW EXECUTE FUNCTION sft_t04_append_only_guard();
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_trigger
                 WHERE tgname = 'trg_explanation_frozen'
                   AND tgrelid = 'explanation'::regclass) THEN
    CREATE TRIGGER trg_explanation_frozen
      BEFORE UPDATE OR DELETE ON explanation
      FOR EACH ROW EXECUTE FUNCTION sft_t04_append_only_guard();
  END IF;
END $$;

COMMENT ON CONSTRAINT fk_explanation_frozen ON explanation IS
  'SDD-T04-SPEC-004/决策54：model_version+snapshot_id 复合外键，RESTRICT，解释与预测同批次冻结';
COMMENT ON TABLE gate_reject_log IS
  'SDD-T04-SPEC-004/契约29：承重墙拒绝事件单独计数，append-only，不淹没于普通错误';
