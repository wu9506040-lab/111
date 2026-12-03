"""SDD-T01-SPEC-A8 / SDD-T01-SPEC-A9 / S-T01-T03：W1 双时间知识边界纯函数。

A9 截断口径（与 S-T01-T04 的 005_asof_views_rls.sql 中 v_*_asof 表函数逐字同口径，
T04 写视图时直接复用本定义，不另立等价口径）：

    knowledge_time(row) = COALESCE(row.business_known_at, row.known_at)
    is_visible(row, as_of) = knowledge_time(row) <= as_of

- business_known_at 非空（经审批）时以它为边界（审批放宽）；为空时以 known_at
  为边界（保守首获知）。
- ingest_at 是物理落库时刻，任何情况下不得充当知识边界（施工图纸 §3.2.1）。
- occurred_at 是业务发生时间，也不充当知识边界。
- 同一实体键 + 时间桶取 version_seq 最大值由视图 / SQL 层负责；本模块只做行级
  知识边界判定，不做去重。
- 所有时间参数必须 aware datetime；naive 输入一律拒绝。
- 纯函数：无状态、无 IO、无副作用，同一输入重复调用结果一致。
"""

from __future__ import annotations

from datetime import datetime


def require_aware(value: datetime, *, field: str = "datetime") -> datetime:
    """返回 aware datetime；naive datetime 拒绝（架构与编码约定 §3.2）。"""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} 必须是 aware datetime，禁止 naive datetime")
    return value


def knowledge_time(
    business_known_at: datetime | None,
    known_at: datetime | None,
) -> datetime | None:
    """COALESCE(business_known_at, known_at) 的纯函数实现（A8）。

    两者皆空时返回 None，等价于 SQL 的 COALESCE(NULL, NULL) = NULL。
    返回传入对象本身（不做时区转换），保证幂等与可复算。
    """
    if business_known_at is not None:
        require_aware(business_known_at, field="business_known_at")
    if known_at is not None:
        require_aware(known_at, field="known_at")
    return business_known_at if business_known_at is not None else known_at


def is_knowledge_visible(
    *,
    business_known_at: datetime | None,
    known_at: datetime | None,
    as_of: datetime,
) -> bool:
    """A9 截断判定：仅当 knowledge_time(row) <= as_of 时可见。

    等价于 v_*_asof 的 WHERE 条件与 asof_guard 的 RLS 判定口径。
    """
    require_aware(as_of, field="as_of")
    boundary = knowledge_time(business_known_at, known_at)
    return boundary is not None and boundary <= as_of
