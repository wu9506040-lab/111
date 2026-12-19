"""全站统一财务核算、严格数值/单位解析与北京时间工具（SSOT）。

设计铁律：
1. 绝不把亏损算成盈利：允许真实负毛利（unit_cost > unit_price），严禁 max(0.02, ...) 保底。
2. 绝不凭空捏造价格与毛利：严禁使用 `unit_price or 45.0`、`gross_margin or 0.36` 掩盖 0 元赠品或缺失财务主数据。
3. 绝不静默截断数值：严格识别科学计数法、人民币符号、万/千量级、百分号，对无法无歧义换算的文本与外币明确拦截报错。
4. 全站业务审计与审批时间戳统一按北京时间（UTC+8）落库。
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any

BEIJING_TZ = timezone(timedelta(hours=8))

_FOREIGN_CURRENCY_RE = re.compile(r"(\$|€|£|USD|EUR|GBP|HKD|JPY)", re.IGNORECASE)
_CNY_PREFIX_RE = re.compile(r"^(?:[¥￥]|RMB|CNY)\s*", re.IGNORECASE)
_NUM_CORE_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?$")
_MAGNITUDE_RE = re.compile(
    r"^([+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(万|千)\s*(?:箱|元|件|个|kg|公斤|吨|单)?$"
)
_PERCENT_RE = re.compile(r"^([+-]?(?:\d+(?:\.\d+)?|\.\d+))\s*[%％]$")
_SAFE_CASE_SUFFIX_RE = re.compile(
    r"^([+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(?:箱|元)$"
)


def beijing_now() -> datetime:
    """返回当前北京时间（UTC+8）。"""
    return datetime.now(BEIJING_TZ)


def beijing_now_str() -> str:
    """返回标准格式北京时间字符串 YYYY-MM-DD HH:MM:SS。"""
    return beijing_now().strftime("%Y-%m-%d %H:%M:%S")


def resolve_sku_economics(
    unit_price: Any,
    unit_cost: Any = None,
    gross_margin: Any = None,
) -> dict[str, Any]:
    """全站唯一 SKU 单位经济性核算函数。

    规则：
    - 同时存在 unit_price > 0 与 unit_cost > 0 时，严格按 `unit_profit = unit_price - unit_cost` 计算，
      允许负毛利（亏损），忽略陈旧的 gross_margin 列。
    - 若 unit_price == 0 且 unit_cost > 0（如 0 元赠品/试吃装），真实单位毛利为 `-unit_cost`（成本支出）。
    - 若 unit_price == 0 且 unit_cost == 0（未维护财务主数据），标记 `is_unpriced=True`，
      单位利润严格为 `0.0`，绝不捏造 ¥45 / 36%。
    - 若仅有 unit_price > 0 且 unit_cost 为空/0，才允许使用已提供的 gross_margin（绝不硬塞 0.36）。
    """
    try:
        up = float(unit_price) if unit_price is not None and unit_price != "" else 0.0
    except (TypeError, ValueError):
        up = 0.0
    try:
        uc = float(unit_cost) if unit_cost is not None and unit_cost != "" else 0.0
    except (TypeError, ValueError):
        uc = 0.0
    gm_raw: float | None
    try:
        gm_raw = float(gross_margin) if gross_margin is not None and gross_margin != "" else None
    except (TypeError, ValueError):
        gm_raw = None

    if not math.isfinite(up):
        up = 0.0
    if not math.isfinite(uc):
        uc = 0.0
    if gm_raw is not None and not math.isfinite(gm_raw):
        gm_raw = None

    # 兼容若历史库误存了百分数形式（如 36.5 而非 0.365），仅当绝对值 > 1.5 时自动按百分数归一
    if gm_raw is not None and abs(gm_raw) > 1.5:
        gm_raw = gm_raw / 100.0

    if up <= 0.0 and uc <= 0.0:
        return {
            "unit_price": 0.0,
            "unit_cost": 0.0,
            "unit_profit": 0.0,
            "gross_margin": 0.0,
            "is_unpriced": True,
            "is_loss_making": False,
        }

    if up <= 0.0 and uc > 0.0:
        # 0 元赠品/试吃装：产生真实成本支出，无收入
        return {
            "unit_price": 0.0,
            "unit_cost": round(uc, 4),
            "unit_profit": round(-uc, 4),
            "gross_margin": -1.0,
            "is_unpriced": False,
            "is_loss_making": True,
        }

    if uc > 0.0:
        unit_profit = up - uc
        gm = unit_profit / up
        return {
            "unit_price": round(up, 4),
            "unit_cost": round(uc, 4),
            "unit_profit": round(unit_profit, 4),
            "gross_margin": round(gm, 4),
            "is_unpriced": False,
            "is_loss_making": unit_profit < 0.0,
        }

    # up > 0 且 uc <= 0：若提供了真实 gross_margin 则按其推导，否则标记待补成本（利润按 0 处理，不捏造 36%）
    if gm_raw is not None and gm_raw != 0.0:
        unit_profit = up * gm_raw
        derived_cost = max(0.0, up - unit_profit)
        return {
            "unit_price": round(up, 4),
            "unit_cost": round(derived_cost, 4),
            "unit_profit": round(unit_profit, 4),
            "gross_margin": round(gm_raw, 4),
            "is_unpriced": False,
            "is_loss_making": unit_profit < 0.0,
        }

    # 有售价但成本与毛利均为 0：标记成本缺失，避免把 100% 营收误算为利润
    return {
        "unit_price": round(up, 4),
        "unit_cost": 0.0,
        "unit_profit": 0.0,
        "gross_margin": 0.0,
        "is_unpriced": True,
        "is_loss_making": False,
    }


def parse_strict_number(
    val: Any,
    *,
    allow_percent: bool = False,
    percent_as_ratio: bool = True,
    allow_magnitude: bool = True,
    allow_currency: bool = True,
) -> tuple[float | None, str | None, str | None]:
    """严格数值解析器：杜绝前缀截断、丢零、外币混算与百分数放大 100 倍。

    返回: (value, error_reason, conversion_note)
    - 空值返回 (None, None, None)
    - 非法/歧义格式返回 (None, 中文拦截原因, None)
    - 合法数值返回 (float_val, None, 可选换算说明)
    """
    if val is None:
        return None, None, None
    if isinstance(val, bool):
        return None, f"布尔值「{val}」不能作为数值导入", None
    if isinstance(val, (int, float)):
        fval = float(val)
        if not math.isfinite(fval):
            return None, f"非法数值「{val}」（NaN/Inf）", None
        return fval, None, None

    raw = str(val).strip()
    if not raw or raw in ("—", "-", "--", "N/A", "n/a", "null", "NULL", "None"):
        return None, None, None

    if raw.startswith("="):
        return None, f"单元格包含未求值公式「{raw[:30]}」，请粘贴为纯数值后再导入", None

    if _FOREIGN_CURRENCY_RE.search(raw):
        return None, f"检测到外币符号「{raw}」，请先折算为人民币（元）后再导入", None

    s = raw.replace(",", "").replace("，", "").replace(" ", "")
    note_parts: list[str] = []

    if _CNY_PREFIX_RE.match(s):
        if not allow_currency:
            return None, f"该字段不允许包含货币符号「{raw}」", None
        s = _CNY_PREFIX_RE.sub("", s)
        note_parts.append("去除人民币符号")

    # 百分数处理
    pm = _PERCENT_RE.match(s)
    if pm:
        if not allow_percent:
            return None, f"该字段不接受百分数「{raw}」，请填写实际数值", None
        num = float(pm.group(1))
        if percent_as_ratio:
            return num / 100.0, None, f"百分数归一: {raw} → {num / 100.0:g}"
        return num, None, f"百分数解析: {raw} → {num:g}"

    # 中文量级（万 / 千）处理
    mm = _MAGNITUDE_RE.match(s)
    if mm:
        if not allow_magnitude:
            return None, f"该字段不支持中文量级后缀「{raw}」，请填写纯数字", None
        base = float(mm.group(1))
        unit_char = mm.group(2)
        factor = 10000.0 if unit_char == "万" else 1000.0
        res = base * factor
        if not math.isfinite(res):
            return None, f"数值溢出「{raw}」", None
        return res, None, f"量级换算: {raw} → {res:g}"

    # 纯数字（含科学计数法 1.5e4）
    if _NUM_CORE_RE.match(s):
        res = float(s)
        if not math.isfinite(res):
            return None, f"数值溢出「{raw}」", None
        if "e" in s.lower():
            note_parts.append(f"科学计数法解析: {raw} → {res:g}")
        return res, None, ("；".join(note_parts) if note_parts else None)

    # 显式安全后缀（仅「箱」或「元」）
    sm = _SAFE_CASE_SUFFIX_RE.match(s)
    if sm:
        res = float(sm.group(1))
        if not math.isfinite(res):
            return None, f"数值溢出「{raw}」", None
        return res, None, f"去除单位后缀: {raw} → {res:g}"

    # 其他含未知单位或脏字符（如 50吨、200个、12箱+3个、abc）：坚决拦截，严禁前缀截断！
    return None, f"数值格式无法安全解析「{raw}」（可能含未配置换算单位或非法字符，已拦截防丢零）", None
