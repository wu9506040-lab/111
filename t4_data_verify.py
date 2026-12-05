"""T4 QA: 对真实 overview 响应逐条取证（判据 1/2/3/6 的数据侧）。"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
payload = json.loads((ROOT / "T4_overview_real.json").read_text(encoding="utf-8"))
data = payload["data"]
total = data["total"]
meta = data["meta"]
details = data["sku_details"]
risks = data["risks"]

print("== envelope ==", sorted(payload.keys()), "code=", payload["code"])
print("== total ==", json.dumps(total, ensure_ascii=False))
print("== meta ==", json.dumps(meta, ensure_ascii=False))

# 判据 1: 总量 = ΣA档p50 + B档参考值；C档不贡献
contrib = []
for row in details:
    h1 = next((h["value"] for h in row["horizons"] if h["horizon"] == 1), None)
    if row["grade"] in ("A", "B") and h1 is not None:
        contrib.append(h1)
    if row["grade"] == "C" and h1 is not None:
        print("!! C档贡献数字:", row["sku_id"], h1)
sum_h1 = round(sum(contrib), 6)
print(f"== 判据1 == total={total['value']} ΣSKU(h1)={sum_h1} 差={abs(total['value'] - sum_h1):.9f}")
grades = [row["grade"] for row in details]
print("grade_counts=", meta["grade_counts"], "实际计数=", {g: grades.count(g) for g in ("A", "B", "C")})
covered = sum(1 for row in details if any(h["value"] is not None for h in row["horizons"]))
print(f"coverage={meta['coverage']} 实际={covered}/{len(details)}={covered/len(details):.6f}")
print("reference_count=", meta["reference_count"], "B档有值数=", sum(1 for row in details if row["grade"] == "B" and any(h["value"] is not None for h in row["horizons"])))

# 判据 2: 历史+预测非空
trend = data["trend"]
print("== 判据2 == history=", len(trend["history"]), "forecast=", len(trend["forecast"]))
print("history[0..2]=", trend["history"][:3])
print("forecast=", json.dumps(trend["forecast"], ensure_ascii=False))

# 判据 3: 风险三类 + 字段齐全
kinds = {"断货": 0, "积压": 0, "证据不足": 0}
missing = 0
for row in risks:
    if not all(row.get(k) for k in ("sku_id", "reason", "severity", "link")):
        missing += 1
    for kind in kinds:
        if kind in row["reason"]:
            kinds[kind] += 1
print("== 判据3 == risks=", len(risks), "三类计数=", kinds, "字段缺失=", missing)
for kind in kinds:
    sample = next((r for r in risks if kind in r["reason"]), None)
    print(f"  样例[{kind}]=", json.dumps(sample, ensure_ascii=False) if sample else "无")

# 判据 6: 无金额字段、三档枚举
FORBIDDEN = {"amount", "sale_amount", "revenue", "profit", "net_profit", "roi", "cost", "unit_cost",
             "gross_margin", "price", "list_price", "money", "金额", "净损益", "净利润", "收益", "毛利"}
found: list[str] = []


def scan(value: object, path: str = "$") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in FORBIDDEN:
                found.append(f"{path}.{key}")
            scan(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            scan(item, f"{path}[{index}]")


scan(data)
print("== 判据6 == 金额字段命中=", found or "无")
print("档位枚举=", sorted(set(grades)), "越界=", [g for g in grades if g not in ("A", "B", "C")])
print("deviation=", json.dumps(data["deviation"], ensure_ascii=False))
