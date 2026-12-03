"""S-PIPE-T01：引用与幂等键集中生成（T02–T08 复用）。

权威源：8步流水线-设计.md §5.1 fail-closed 字段（confirmation_ref、promote_ref、
protocol_ref 等必填无默认）；SDD规格-8步流水线.md 重复提交幂等；
施工图纸 §15.2.2 重复提交幂等返回既有确认单、§4.6 引用只存 ID 与门禁码。

约定：
- opaque 引用（``confirmation_ref`` / ``promote_ref`` / ``event_id`` 等）用 uuid4
  加前缀生成，只作为 ID，不编码业务数值；
- 幂等键由 ``tenant_id`` + 规范化字段集做 SHA-256，重复提交得到同一键；
- ``deterministic_ref`` 用于需要跨重放稳定的事件/审计引用（uuid5）。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from typing import Final

_PREFIXES: Final[Mapping[str, str]] = {
    "confirmation": "cfm",
    "promote": "pmt",
    "event": "evt",
    "lifecycle": "lcy",
    "protocol": "prt",
    "evidence": "evd",
}


def _opaque(kind: str) -> str:
    prefix = _PREFIXES.get(kind)
    if prefix is None:
        raise ValueError(f"未知引用类型：{kind!r}")
    return f"{prefix}_{uuid.uuid4().hex}"


def new_confirmation_ref() -> str:
    """客户第 1 / 第 2 次点击产生的确认引用（必填，无默认值）。"""
    return _opaque("confirmation")


def new_promote_ref() -> str:
    """``promote()`` 八门禁全绿后产生的生效引用；``state=已发布`` 必须非空。"""
    return _opaque("promote")


def new_event_id() -> str:
    """append-only 事件子表的事件引用。"""
    return _opaque("event")


def new_lifecycle_ref() -> str:
    """因子生命周期事件引用。"""
    return _opaque("lifecycle")


def new_protocol_ref() -> str:
    """冻结协议引用。"""
    return _opaque("protocol")


def new_evidence_ref() -> str:
    """证据引用（只存 ID 与门禁码，不存业务数值）。"""
    return _opaque("evidence")


def deterministic_ref(kind: str, *parts: str) -> str:
    """跨重放稳定的引用：同一 kind 与同一 parts 序列得到同一 ID。"""
    prefix = _PREFIXES.get(kind)
    if prefix is None:
        raise ValueError(f"未知引用类型：{kind!r}")
    key = "|".join(parts)
    return f"{prefix}_{uuid.uuid5(uuid.NAMESPACE_URL, key).hex}"


def idempotency_key(
    kind: str,
    *,
    tenant_id: str,
    fields: Mapping[str, object],
) -> str:
    """规范化幂等键：tenant_id 参与，字段顺序无关，重复提交命中同一键。"""
    if not tenant_id:
        raise ValueError("tenant_id 必填：幂等键必须绑定租户锚")
    normalized = {str(key): value for key, value in fields.items()}
    payload = json.dumps(
        {"kind": kind, "tenant_id": tenant_id, "fields": normalized},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


__all__ = [
    "new_confirmation_ref",
    "new_promote_ref",
    "new_event_id",
    "new_lifecycle_ref",
    "new_protocol_ref",
    "new_evidence_ref",
    "deterministic_ref",
    "idempotency_key",
]
