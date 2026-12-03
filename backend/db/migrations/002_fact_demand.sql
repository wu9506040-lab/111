-- SDD-T01-SPEC-3.2 / S-T01-T04（002）：STD 核心事实表——W3 物理约束第二层。
-- DDL 权威来源：施工图纸 §3.2.4「销量事实表 DDL」（字段以施工图纸为准，不精简、不自造）。
-- 四条 CHECK 逐字复用施工图纸 §3.2.3；列级权限逐字复用 §3.2.3。
-- 幂等：CREATE TABLE IF NOT EXISTS + 约束/角色条件补建 + GRANT/REVOKE 可重复执行。

CREATE TABLE IF NOT EXISTS fact_demand (
  tenant_id                   uuid        NOT NULL,
  entity_keys                 jsonb       NOT NULL,   -- 产品/客户/渠道/工厂/地点组合键
  time_bucket                 timestamptz NOT NULL,   -- 时间桶，粒度由配置决定
  measure                     text        NOT NULL,   -- sales/orders/shipments/inventory
  value                       numeric     NOT NULL,
  unit                        text        NOT NULL,
  currency                    text,
  status                      text        NOT NULL,   -- 正常/缺货/退货/排除/未知
  quality_flag                text        NOT NULL,   -- 实测/派生/估算/填补
  occurred_at                 timestamptz NOT NULL,
  known_at                    timestamptz NOT NULL,
  business_known_at           timestamptz,
  business_known_source       text,
  business_known_approval_ref text,
  version_seq                 integer     NOT NULL,
  source_ref                  text        NOT NULL,
  mapping_version             text        NOT NULL,
  cleaning_rule_version       text        NOT NULL,
  ingest_at                   timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, entity_keys, time_bucket, measure, version_seq),
  CONSTRAINT ck_known_after_ingest CHECK (known_at >= ingest_at),
  CONSTRAINT ck_biz_known_order CHECK (
      business_known_at IS NULL OR business_known_at <= known_at),
  CONSTRAINT ck_biz_known_approval CHECK (
      (business_known_at IS NULL) = (business_known_approval_ref IS NULL)),
  CONSTRAINT ck_biz_known_source CHECK (
      (business_known_at IS NULL) = (business_known_source IS NULL))
);

-- 半初始化自愈：表已存在但四条 CHECK 缺失时补建，约束名与施工图纸逐字一致。
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                 WHERE conname = 'ck_known_after_ingest' AND conrelid = 'fact_demand'::regclass) THEN
    ALTER TABLE fact_demand ADD CONSTRAINT ck_known_after_ingest CHECK (known_at >= ingest_at);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                 WHERE conname = 'ck_biz_known_order' AND conrelid = 'fact_demand'::regclass) THEN
    ALTER TABLE fact_demand ADD CONSTRAINT ck_biz_known_order CHECK (
        business_known_at IS NULL OR business_known_at <= known_at);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                 WHERE conname = 'ck_biz_known_approval' AND conrelid = 'fact_demand'::regclass) THEN
    ALTER TABLE fact_demand ADD CONSTRAINT ck_biz_known_approval CHECK (
        (business_known_at IS NULL) = (business_known_approval_ref IS NULL));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                 WHERE conname = 'ck_biz_known_source' AND conrelid = 'fact_demand'::regclass) THEN
    ALTER TABLE fact_demand ADD CONSTRAINT ck_biz_known_source CHECK (
        (business_known_at IS NULL) = (business_known_source IS NULL));
  END IF;
END $$;

-- A9/A10：as_of 截断取数支撑索引（施工图纸 §3.2.4）。
CREATE INDEX IF NOT EXISTS idx_fact_asof ON fact_demand (tenant_id, time_bucket, known_at);

-- PG 无 CREATE ROLE IF NOT EXISTS，用 DO 块保证幂等。
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'role_demand_writer') THEN
    CREATE ROLE role_demand_writer NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'role_approver') THEN
    CREATE ROLE role_approver NOLOGIN;
  END IF;
END $$;

-- 列级权限（施工图纸 §3.2.3）：录入角色可写基础字段，审批服务凭据唯一可绑业务可知三字段。
-- PG 语义：表级 GRANT UPDATE 会让所有列可写，列级 REVOKE 无法撤销表级派生的列权限
-- （实测 has_column_privilege 仍为 true）。故采用"先撤表级 UPDATE、再逐列白名单授权"，
-- 物理强制 business_known_at / business_known_source / business_known_approval_ref /
-- known_at / ingest_at 五列对录入角色不可写，净效果与施工图纸 REVOKE 意图一致。
REVOKE UPDATE ON fact_demand FROM role_demand_writer;
GRANT UPDATE (
  tenant_id, entity_keys, time_bucket, measure, value, unit, currency,
  status, quality_flag, occurred_at, version_seq, source_ref,
  mapping_version, cleaning_rule_version
) ON fact_demand TO role_demand_writer;
GRANT UPDATE (business_known_at, business_known_source, business_known_approval_ref)
  ON fact_demand TO role_approver;

COMMENT ON COLUMN fact_demand.business_known_at IS
  'SDD-T01-SPEC-3.2：经审批的业务可知时间；与 source/approval_ref 同生共死；knowledge_time = COALESCE(business_known_at, known_at)';
COMMENT ON COLUMN fact_demand.ingest_at IS
  'SDD-T01-SPEC-3.2：物理落库时刻，任何情况下不得充当知识边界（施工图纸 §3.2.1）';
