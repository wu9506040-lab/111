-- SDD-T01-SPEC-3.1 / S-T01-T04（001）：ODS 原始区——原始字节留底 + 批次号 + SHA-256 指纹。
-- DDL 权威来源：技术架构方案 §8.2「原始事实表与标准事实表 DDL」（ods.raw_snapshot）。
-- 幂等：CREATE SCHEMA IF NOT EXISTS + CREATE TABLE IF NOT EXISTS，重复执行不报错、不重复建表。

CREATE SCHEMA IF NOT EXISTS ods;

CREATE TABLE IF NOT EXISTS ods.raw_snapshot (
  batch_id        uuid        NOT NULL,
  row_no          integer     NOT NULL,
  sha256          text        NOT NULL,   -- 原始文件字节级指纹，与 batch_id 同批绑定
  payload         jsonb       NOT NULL,   -- 原始字节 / 34 列原样留底
  evidence_grades jsonb       NOT NULL,   -- 四个 *_grade 证据标记（命名见架构与编码约定 §3.1）
  real_fields     text[]      NOT NULL,   -- 真实字段清单
  ingested_at     timestamptz NOT NULL,   -- 物理落库时刻
  PRIMARY KEY (batch_id, row_no)
);

COMMENT ON COLUMN ods.raw_snapshot.ingested_at IS
  'SDD-T01-SPEC-3.1：物理落库时刻，任何情况下不得充当知识边界（施工图纸 §3.2.1）';
COMMENT ON COLUMN ods.raw_snapshot.sha256 IS
  'SDD-T01-SPEC-3.1：原始文件字节级指纹，与同批 batch_id 绑定';
