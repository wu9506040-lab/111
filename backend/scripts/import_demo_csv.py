"""T02 演示数据导入器：34 列 CSV → ODS 行快照 + 批次号 + SHA-256。

当前数据只是临时输入，将来整体替换真实企业数据：
本脚本只负责"读文件 → 贴批次号与指纹 → 交服务层"，不含业务规则；
清洗规则全部在 `core/profiling` 与 `services/cleaning_service.py`。

用法：
    python backend/scripts/import_demo_csv.py              # 摘要取证（不写库）
    python backend/scripts/import_demo_csv.py --import     # 接入到 M1 注册表
    python backend/scripts/import_demo_csv.py --emit-sql   # 打印批次登记 SQL
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import sys
import uuid
from datetime import date
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend.app.core.profiling.models import RawRow  # noqa: E402
from backend.app.services import cleaning_service  # noqa: E402

DEFAULT_CSV = _PROJECT_ROOT / "poC数据" / "PoC演示数据-真实底座加模拟补丁.csv"
EXPECTED_COLUMNS = 34
SOURCE_SCHEMA_VERSION = "34col-v1"

_DATE_FIELDS = frozenset({"occurred_at", "known_at", "business_known_at"})
_INT_FIELDS = frozenset(
    {
        "is_stockout",
        "stock_hour6_22_cnt",
        "is_promo",
        "holiday_flag",
        "activity_flag",
        "ingest_delay_days",
        "version_seq",
        "city_id",
        "store_id",
        "management_group_id",
        "first_category_id",
        "second_category_id",
        "third_category_id",
    }
)
_FLOAT_FIELDS = frozenset(
    {
        "sale_amount",
        "discount",
        "precpt",
        "avg_temperature",
        "avg_humidity",
        "avg_wind_level",
        "list_price",
        "actual_price",
        "unit_cost",
        "gross_margin",
    }
)


def compute_sha256(path: Path) -> str:
    """按文件字节计算 SHA-256（断电重启重导同一文件哈希必须一致）。"""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def make_batch_id(source_ref: str, sha256: str) -> str:
    """批次号由 source_ref + 文件指纹稳定派生，同文件重复导入幂等。"""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{source_ref}|{sha256}"))


def _coerce(key: str, value: str) -> object:
    """按字段类型把 CSV 字符串转成 RawRow 可校验的值。"""
    if value == "":
        return None
    if key in _DATE_FIELDS:
        return date.fromisoformat(value)
    if key in _INT_FIELDS:
        return int(float(value))
    if key in _FLOAT_FIELDS:
        return float(value)
    return value


def load_rows(path: Path) -> tuple[list[str], list[RawRow]]:
    """读取 CSV（utf-8-sig 去 BOM），返回列名与 34 列行快照。"""
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        columns = list(reader.fieldnames or [])
        if len(columns) != EXPECTED_COLUMNS:
            raise ValueError(
                f"期望 {EXPECTED_COLUMNS} 列，实际 {len(columns)} 列：{columns}"
            )
        rows: list[RawRow] = []
        for row_no, raw in enumerate(reader, start=1):
            data: dict[str, object] = {}
            for key, value in raw.items():
                if key is None:
                    continue
                data[key] = _coerce(key, value)
            data.setdefault("unit", "件")
            data.setdefault("version_seq", 1)
            data["row_no"] = row_no
            rows.append(RawRow.model_validate(data))
    return columns, rows


def summarize(columns: list[str], rows: list[RawRow], sha256: str, batch_id: str) -> str:
    """输出可核验的摘要：行数/列数/SKU/缺货/促销/模拟字段标记。"""
    skus = {row.product_id for row in rows}
    stockout = sum(1 for row in rows if row.is_stockout)
    promo = sum(1 for row in rows if row.discount < 1.0)
    simulated = sorted(
        {field for row in rows for field in ("known_at_grade", "price_cost_grade", "channel_grade")
         if getattr(row, field, None) == "模拟"}
    )
    total = len(rows)
    return "\n".join(
        [
            f"文件: {DEFAULT_CSV.name}",
            f"列数: {len(columns)} (期望 {EXPECTED_COLUMNS})",
            f"数据行: {total:,}",
            f"SKU 数: {len(skus)}",
            f"缺货行: {stockout:,} ({stockout / total:.1%})",
            f"促销行: {promo:,} ({promo / total:.1%})",
            f"模拟字段标记: {', '.join(simulated)}",
            f"sha256: {sha256}",
            f"batch_id: {batch_id}",
        ]
    )


def emit_sql(batch_id: str, sha256: str) -> str:
    """打印与 `db/seeds/demo_37471_rows.sql` 同口径的批次登记语句。"""
    return (
        "INSERT INTO ods.raw_snapshot (batch_id, row_no, sha256, payload, "
        "evidence_grades, real_fields, ingested_at) VALUES (\n"
        f"  '{batch_id}', 0, '{sha256}', "
        "'{\"seed\": true, \"row_count\": 37471}'::jsonb,\n"
        "  '{\"known_at_grade\":\"模拟\"}'::jsonb, "
        "ARRAY['sale_amount']::text[], '2026-12-03T00:00:00Z'::timestamptz\n"
        ") ON CONFLICT (batch_id, row_no) DO NOTHING;"
    )


def main() -> None:
    """CLI 入口：默认只做取证摘要，不写任何库。"""
    parser = argparse.ArgumentParser(description="T02 演示数据导入器")
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV, help="34 列 CSV 路径")
    parser.add_argument(
        "--source-ref", default=DEFAULT_CSV.name, help="批次派生的来源标识"
    )
    parser.add_argument(
        "--import", dest="do_import", action="store_true", help="接入到 M1 内存注册表"
    )
    parser.add_argument("--emit-sql", action="store_true", help="打印批次登记 SQL")
    args = parser.parse_args()

    sha256 = compute_sha256(args.csv)
    batch_id = make_batch_id(args.source_ref, sha256)
    columns, rows = load_rows(args.csv)

    if args.emit_sql:
        print(emit_sql(batch_id, sha256))
        return

    print(summarize(columns, rows, sha256, batch_id))
    if args.do_import:
        batch = cleaning_service.create_batch(
            rows,
            source_type="file",
            source_ref=args.source_ref,
            expected_schema_version=SOURCE_SCHEMA_VERSION,
            raw_bytes=args.csv.read_bytes(),
        )
        print(f"已接入批次: {batch.batch_id} (status={batch.status}, rows={batch.row_count})")


if __name__ == "__main__":
    main()
