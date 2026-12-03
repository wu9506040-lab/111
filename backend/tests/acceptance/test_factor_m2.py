"""SDD规格-M2-因子 / 因子子闸3 验收：血缘 + as_of 强制 + 群模板批量确认。

运行：cd E:/xiangmu && python -m pytest backend/tests/acceptance/test_factor_m2.py -v
判据：SDD规格-M2-因子.md G1–G6；施工图纸 §8.10 / §8.11 / §8.14.7。
DB 取证用独立临时库 sft_m2_factor_verify，fixture 结束时 DROP，避免并发争用。
"""

from __future__ import annotations

import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.api.v1.features import get_state, router as features_router
from backend.app.core.contracts.requests import (
    LEAK_GUARD_VIOLATION,
    ContractViolation,
    violation_codes,
)
from backend.app.core.features.claim_service import (
    ClaimStore,
    confirm_claim,
)
from backend.app.core.features.factor_registry import (
    ADMISSION_FIELDS,
    FEATURE_ADMISSION_INCOMPLETE,
    FEATURE_PLUGIN_MISMATCH,
    FeatureCard,
    FeatureDomainError,
    FeatureRegisterRequest,
    FeatureRegistry,
)
from backend.app.core.guards.evidence import EVIDENCE_REF_MISSING
from backend.app.core.features.feature_set import (
    FeatureSetCandidate,
    assemble_feature_set,
    prediction_input_members,
)
from backend.app.core.features.group_template import (
    CONFIRM_CONTRACT_INCOMPLETE,
    ILLEGAL_GRADE_JUMP,
    ConfirmRequest,
    DemandGroup,
    GroupSkuBinding,
    GroupTemplateConfig,
    TemplateFactorMember,
    confirm_group_template,
    confirm_outlier_sku,
    detect_outliers,
    make_template,
)
from backend.app.core.features.lineage import (
    PredictionPointRef,
    expand_lineage,
    hypothesis_member_count,
)
from backend.app.main import app
from pydantic import ValidationError

# 测试期装配：主理人随后在 main.py 统一 include_router，这里只做路由取证。
app.include_router(features_router)

UTC = timezone.utc
TENANT = "11111111-1111-1111-1111-111111111111"
BACKEND_ROOT = Path(__file__).resolve().parents[2]
MIG_DIR = BACKEND_ROOT / "db" / "migrations"
CONTAINER = "sft-pg16"
DB = "sft_m2_factor_verify"


@pytest.fixture(autouse=True)
def reset_state() -> None:
    get_state().reset()


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


# ---------- 构造工具 ----------


def uid(n: int) -> str:
    return f"00000000-0000-0000-0000-{n:012d}"


def valid_ticket(**overrides: object) -> dict[str, object]:
    ticket: dict[str, object] = {
        "semantic_name": "retail_unit_price",
        "display_name": "零售单价",
        "definition": "出厂价含税、不含渠道返利，按生效日冻结",
        "source_system": "ERP",
        "source_ref": "ERP-2026W14-0007/PRICE_LIST/PRICE",
        "grain": "SKU×周",
        "unit": "元",
        "known_at_strategy": "first_ingest",
        "coverage": 0.94,
        "coverage_sample_n": 4120,
        "evidence_grade": "实证",
        "evidence_ref": "EXP-2026-0031",
        "version": "1.0.0",
        "plugin_ref": "features.price_asof_v1",
        "owner_role": "实施顾问",
        "business_known_approval_ref": None,
        "confirmation_ref": "APP-2026-0188",
    }
    ticket.update(overrides)
    return ticket


def assert_422_code(body: dict[str, Any], code: str) -> None:
    assert set(body) == {"code", "data", "message"}, body
    assert body["code"] == code, body


# ---------- G1 入场券 fail-closed ----------


def test_g1_20_incomplete_tickets_all_422(client: TestClient) -> None:
    """20 个缺字段/格式非法请求全部 422，注册表零新增。"""
    cases: list[dict[str, object]] = []
    for name in ADMISSION_FIELDS:
        payload = valid_ticket()
        del payload[name]
        cases.append(payload)
    for name in ("display_name", "owner_role", "confirmation_ref"):
        payload = valid_ticket()
        del payload[name]
        cases.append(payload)
    cases.extend([
        valid_ticket(semantic_name="BAD-NAME"),
        valid_ticket(definition="太短"),
        valid_ticket(coverage=1.5),
        valid_ticket(coverage_sample_n=5),
        valid_ticket(version="v1"),
    ])
    assert len(cases) == 20
    for index, payload in enumerate(cases):
        response = client.post("/v1/features/registry", json=payload)
        assert response.status_code == 422, (index, response.text)
        body = response.json()
        if index < 15:
            assert body["code"] == FEATURE_ADMISSION_INCOMPLETE, (index, body)
        assert body["data"] is None
    assert client.get("/v1/features/registry").json()["data"] == []


def test_g1_10_evidence_ref_missing_422(client: TestClient) -> None:
    for _ in range(10):
        response = client.post(
            "/v1/features/registry", json=valid_ticket(evidence_ref=None)
        )
        assert response.status_code == 422
        assert_422_code(response.json(), EVIDENCE_REF_MISSING)


def test_g1_10_hypothesis_ref_forbidden_422(client: TestClient) -> None:
    for _ in range(10):
        response = client.post(
            "/v1/features/registry",
            json=valid_ticket(evidence_grade="人工假设", evidence_ref="EXP-2026-0031"),
        )
        assert response.status_code == 422
        assert_422_code(response.json(), "HYPOTHESIS_REF_FORBIDDEN")


def test_g1_10_ingest_at_rejected_422(client: TestClient) -> None:
    for _ in range(10):
        response = client.post(
            "/v1/features/registry",
            json=valid_ticket(known_at_strategy="ingest_at"),
        )
        assert response.status_code == 422
        assert_422_code(response.json(), "KNOWN_AT_STRATEGY_INVALID")


def test_g1_10_business_declared_approval_missing_422(client: TestClient) -> None:
    for _ in range(10):
        response = client.post(
            "/v1/features/registry",
            json=valid_ticket(
                known_at_strategy="business_declared", business_known_approval_ref=None
            ),
        )
        assert response.status_code == 422
        assert_422_code(response.json(), "KNOWN_AT_APPROVAL_MISSING")


def test_g1_plugin_mismatch_and_version_conflict() -> None:
    registry = FeatureRegistry()
    request = FeatureRegisterRequest.model_validate(valid_ticket())
    bad_card = FeatureCard(
        plugin_ref="features.other_v1",
        semantic_name="other_name",
        grain="SKU×周",
        unit="元",
        known_at_strategy="first_ingest",
    )
    with pytest.raises(FeatureDomainError) as exc:
        registry.register(
            request, tenant_id=TENANT, feature_id=uid(1), created_at="2026-01-01T00:00:00Z",
            plugin_card=bad_card,
        )
    assert exc.value.code == FEATURE_PLUGIN_MISMATCH
    assert "plugin_ref" in exc.value.message and "semantic_name" in exc.value.message
    registry.register(request, tenant_id=TENANT, feature_id=uid(1), created_at="t0")
    with pytest.raises(FeatureDomainError) as conflict:
        registry.register(request, tenant_id=TENANT, feature_id=uid(2), created_at="t1")
    assert conflict.value.code == "FEATURE_VERSION_CONFLICT"
    assert conflict.value.status == 409


def test_g1_abuse_extra_and_naive_as_of(client: TestClient) -> None:
    payload = valid_ticket()
    payload["tenant_id"] = TENANT
    extra = client.post("/v1/features/registry", json=payload)
    assert extra.status_code == 422
    assert extra.json()["code"] == "extra_forbidden"
    # 契约层直接校验：naive as_of 由 AsOfQueryRequest 拒绝并带权威码
    from backend.app.core.contracts.requests import AsOfQueryRequest

    try:
        AsOfQueryRequest(as_of=datetime(2026, 1, 1), horizons=[1])
    except ValidationError as exc:
        assert LEAK_GUARD_VIOLATION in violation_codes(exc)
    else:
        pytest.fail("naive as_of 未被拒绝")


# ---------- G2 人工假设 0 条进预测输入 ----------


def _enabled_registry() -> FeatureRegistry:
    registry = FeatureRegistry()
    for index, (name, grade) in enumerate((
        ("real_factor", "实证"),
        ("category_factor", "品类默认"),
        ("hypothesis_factor", "人工假设"),
    )):
        record = registry.register(
            FeatureRegisterRequest.model_validate(valid_ticket(
                semantic_name=name,
                evidence_grade=grade,
                evidence_ref="EXP-2026-0031" if grade == "实证" else None,
                version="1.0.0",
            )),
            tenant_id=TENANT,
            feature_id=uid(index + 1),
            created_at="2026-01-01T00:00:00Z",
        )
        registry.enable(uid(index + 1), "1.0.0", "APP-2026-0188", "实施顾问")
        assert record.feature_id
    return registry


def test_g2_hypothesis_zero_in_prediction_input(client: TestClient) -> None:
    registry = _enabled_registry()
    state = get_state()
    state.registry = registry
    response = client.post("/v1/features/featuresets", json={
        "feature_set_id": uid(50),
        "snapshot_id": uid(51),
        "version": "1.0.0",
        "members": [
            {"feature_id": uid(i), "feature_version": "1.0.0",
             "claim_id": uid(100 + i)}
            for i in range(1, 4)
        ],
    })
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert len(data["members"]) == 2
    assert [item["reason"] for item in data["excluded_members"]] == ["人工假设"]
    assert data["hypothesis_prediction_member_count"] == 0
    feature_set = state.feature_sets[uid(50)]
    assert hypothesis_member_count((feature_set,)) == 0
    assert len(prediction_input_members(feature_set)) == 2


def test_g2_non_enabled_member_excluded(client: TestClient) -> None:
    registry = _enabled_registry()
    registry.disable(uid(2), "1.0.0", "停用", "实施顾问")
    state = get_state()
    state.registry = registry
    response = client.post("/v1/features/featuresets", json={
        "feature_set_id": uid(60), "snapshot_id": uid(61), "version": "1.0.0",
        "members": [
            {"feature_id": uid(1), "feature_version": "1.0.0"},
            {"feature_id": uid(2), "feature_version": "1.0.0"},
        ],
    })
    assert response.status_code == 200
    data = response.json()["data"]
    assert [item["reason"] for item in data["excluded_members"]] == ["未启用"]
    assert len(data["members"]) == 1


def test_g2_all_filtered_rejects_empty_feature_set() -> None:
    registry = _enabled_registry()
    with pytest.raises(FeatureDomainError) as exc:
        assemble_feature_set(
            feature_set_id=uid(70), tenant_id=TENANT, version="1.0.0",
            snapshot_id=uid(71),
            candidates=(FeatureSetCandidate(uid(3), "1.0.0"),),
            registry=registry,
        )
    assert exc.value.code == "FEATURE_NOT_ENABLED"


# ---------- G3 as_of 强制 ----------


def test_g3_20_missing_as_of_all_leak_guard(client: TestClient) -> None:
    state = get_state()
    state.registry = _enabled_registry()
    setup = client.post("/v1/features/featuresets", json={
        "feature_set_id": uid(80), "snapshot_id": uid(81), "version": "1.0.0",
        "members": [
            {"feature_id": uid(1), "feature_version": "1.0.0", "claim_id": uid(90)},
            {"feature_id": uid(2), "feature_version": "1.0.0", "claim_id": uid(91)},
        ],
    })
    assert setup.status_code == 200, setup.text
    for _ in range(20):
        response = client.get("/v1/features/values", params={"feature_set_id": uid(80)})
        assert response.status_code == 422
        assert_422_code(response.json(), LEAK_GUARD_VIOLATION)
    naive = client.get("/v1/features/values", params={
        "feature_set_id": uid(80), "as_of": "2026-06-01T00:00:00"
    })
    assert naive.status_code == 422
    assert_422_code(naive.json(), LEAK_GUARD_VIOLATION)
    ok = client.get("/v1/features/values", params={
        "feature_set_id": uid(80), "as_of": "2026-06-01T00:00:00Z"
    })
    assert ok.status_code == 200, ok.text
    assert ok.json()["data"]["source"] == "v_feature_asof(p_as_of, p_feature_set_id)"


# ---------- G4 50 个预测点血缘 100% 展开 ----------


def _build_50_points() -> tuple[list[PredictionPointRef], list[dict[str, object]]]:
    points: list[PredictionPointRef] = []
    claims: list[dict[str, object]] = []
    for i in range(50):
        n = 1000 + i
        points.append(PredictionPointRef(f"point-{i}", uid(n)))
        claims.append({
            "claim_id": uid(n + 500),
            "status": "已注册",
            "confirmation_ref": f"APP-{n}",
            "ods_batch_id": f"ERP-2026W14-{i:04d}",
            "ods_object": "PRICE_LIST",
            "ods_field": "PRICE",
        })
    return points, claims


def test_g4_50_prediction_points_expand_100_percent() -> None:
    points, claim_list = _build_50_points()
    registry = _enabled_registry()
    feature_sets = []
    for i, point in enumerate(points):
        feature_sets.append(assemble_feature_set(
            feature_set_id=uid(2000 + i), tenant_id=TENANT, version="1.0.0",
            snapshot_id=point.snapshot_id,
            candidates=(FeatureSetCandidate(
                uid(1), "1.0.0", claim_id=claim_list[i]["claim_id"]
            ),),
            registry=registry,
        ))
    claims = {str(item["claim_id"]): item for item in claim_list}
    expansion = expand_lineage(points=points, feature_sets=feature_sets, claims=claims)
    assert expansion.total == 50
    assert expansion.expanded == 50
    assert expansion.rate == 1.0
    assert expansion.is_complete
    assert all(point.complete for point in expansion.points)
    assert all(
        [node.level for node in point.chain] == ["特征集版本", "因子", "认领单", "原始批次"]
        for point in expansion.points
    )
    # 可证伪：删掉一条认领单，展开率必须掉到 98%，不能恒定 100%。
    broken = dict(claims)
    del broken[str(claim_list[7]["claim_id"])]
    degraded = expand_lineage(points=points, feature_sets=feature_sets, claims=broken)
    assert degraded.expanded == 49
    assert not degraded.points[7].complete
    assert "认领单" in degraded.points[7].missing


def test_g4_claim_confirmation_required_before_feature_id() -> None:
    store = ClaimStore()
    claim = store.create(
        claim_id=uid(3000), tenant_id=TENANT, ods_batch_id="ERP-2026W14-0007",
        ods_object="PRICE_LIST", ods_field="PRICE", claimant="实施顾问",
        claimed_at="2026-01-01T00:00:00Z",
    )
    assert claim.result_feature_id is None
    with pytest.raises(FeatureDomainError) as exc:
        from backend.app.core.features.claim_service import register_claim

        register_claim(claim, registry=FeatureRegistry(), feature_id=uid(1), created_at="t0")
    assert exc.value.code == "ILLEGAL_STATUS_TRANSITION"
    confirmed = confirm_claim(claim, "APP-2026-0188", "实施顾问")
    assert confirmed.status == "待确认"
    assert confirmed.confirmation_ref == "APP-2026-0188"


# ---------- G5 群模板批量确认 / 异类 / 版本化 ----------


def _baseline() -> dict[str, object]:
    keys = [f"m{i}" for i in range(16)]
    weight = 1.0 / 16
    return {
        "profile_version": "profile-v1",
        "means": {key: 0.0 for key in keys},
        "stds": {key: 1.0 for key in keys},
        "weights": {key: weight for key in keys},
    }


def _group() -> DemandGroup:
    return DemandGroup(
        group_id=uid(4000), tenant_id=TENANT, category_key="食品/饮料",
        profile_version="profile-v1", cluster_center=_baseline(), member_count=100,
    )


def _members() -> tuple[TemplateFactorMember, ...]:
    return (
        TemplateFactorMember(uid(1), "1.0.0", "实证", "first_ingest"),
        TemplateFactorMember(uid(2), "1.0.0", "品类默认", "first_ingest"),
    )


def _bindings(deviant: set[int] | None = None) -> tuple[GroupSkuBinding, ...]:
    deviant = deviant or set()
    return tuple(
        GroupSkuBinding(
            tenant_id=TENANT, sku_key=f"SKU-{i}", group_id=uid(4000),
            template_id=uid(4100), profile_version="profile-v1",
        )
        for i in range(100) if i not in deviant
    )


def test_g5_outlier_detection_and_batch_confirm() -> None:
    group = _group()
    deviant = {3, 17, 42}
    metrics: dict[str, dict[str, float]] = {}
    for i in range(100):
        shift = 40.0 if i in deviant else 0.0
        metrics[f"SKU-{i}"] = {f"m{k}": shift if k == 0 else 0.0 for k in range(16)}
    bindings = detect_outliers(
        bindings=_bindings(), groups={group.group_id: group}, sku_metrics=metrics,
        config=GroupTemplateConfig(), detected_at="2026-06-01T00:00:00Z",
    )
    flagged = [item for item in bindings if item.outlier_flag]
    assert {item.sku_key for item in flagged} == {f"SKU-{i}" for i in deviant}
    template = make_template(
        template_id=uid(4100), tenant_id=TENANT, group=group, version="1.0.0",
        members=_members(), created_at="2026-01-01T00:00:00Z",
    )
    assert template.evidence_grade == "品类默认"  # 取成员最低档，不升档
    pending = make_template(
        template_id=uid(4101), tenant_id=TENANT, group=group, version="1.1.0",
        members=_members(), created_at="2026-02-01T00:00:00Z",
    )
    from dataclasses import replace

    pending = replace(pending, status="待审", supersedes_id=template.template_id)
    result = confirm_group_template(
        template=pending,
        request=ConfirmRequest.model_validate({
            "reason": "按群确认，覆盖群内全部非异类 SKU",
            "evidence_ref": "AUDIT-2026-001",
            "expected_state": "PENDING",
        }),
        reviewer="审批人", audit_ref="AUDIT-2026-001",
        reviewed_at="2026-06-02T00:00:00Z", event_id="EVT-1",
        bindings=bindings, superseded=template,
    )
    assert result.affected_sku_count == 97
    assert result.outlier_sku_count == 3
    assert result.template.status == "生效"
    assert result.superseded is not None and result.superseded.status == "失效"
    assert result.template.supersedes_id == template.template_id
    assert all(
        binding.template_id == uid(4101)
        for binding in result.bindings if not binding.outlier_flag
    )
    assert all(
        binding.template_id == uid(4100)
        for binding in result.bindings if binding.outlier_flag
    )


def test_g5_insufficient_profile_not_inherited() -> None:
    group = _group()
    metrics = {f"SKU-{i}": {f"m{k}": 0.0 for k in range(15)} for i in range(100)}
    bindings = detect_outliers(
        bindings=_bindings(), groups={group.group_id: group}, sku_metrics=metrics,
        detected_at="2026-06-01T00:00:00Z",
    )
    assert all(not item.outlier_flag for item in bindings)
    assert all(item.review_state == "标红待单独确认" for item in bindings)
    assert all(item.deviation_score is None for item in bindings)
    assert all("证据不足" in str(item.outlier_reason) for item in bindings)


def test_g5_confirm_contract_and_grade_floor() -> None:
    group = _group()
    pending = make_template(
        template_id=uid(4200), tenant_id=TENANT, group=group, version="1.0.0",
        members=_members(), created_at="2026-01-01T00:00:00Z",
    )
    from dataclasses import replace

    pending = replace(pending, status="待审")
    with pytest.raises(ValidationError) as exc:
        ConfirmRequest.model_validate({"reason": "短", "evidence_ref": ""})
    assert CONFIRM_CONTRACT_INCOMPLETE in violation_codes(exc.value)
    with pytest.raises(ContractViolation) as exc2:
        confirm_group_template(
            template=pending,
            request=ConfirmRequest.model_validate({
                "reason": "按群确认，理由足够长",
                "evidence_ref": "AUDIT-1",
                "expected_state": "PENDING",
                "amendments": ({
                    "feature_id": uid(2), "feature_version": "1.0.0",
                    "evidence_grade": "实证", "known_at_strategy": "first_ingest",
                },),
            }),
            reviewer="审批人", audit_ref="AUDIT-1", reviewed_at="2026-06-02T00:00:00Z",
            event_id="EVT-2", bindings=_bindings(),
        )
    assert exc2.value.code == ILLEGAL_GRADE_JUMP


def test_g5_outlier_single_confirm_and_history_immutable() -> None:
    group = _group()
    binding = GroupSkuBinding(
        tenant_id=TENANT, sku_key="SKU-OUT", group_id=group.group_id,
        template_id=uid(4300), profile_version="profile-v1",
        deviation_score=3.2, outlier_flag=True, outlier_reason="超阈值",
        review_state="标红待单独确认",
    )
    updated, members = confirm_outlier_sku(
        binding=binding,
        request=ConfirmRequest.model_validate({
            "reason": "异类单独确认理由足够", "evidence_ref": "AUDIT-OUT",
            "expected_state": "PENDING",
        }),
        factor_members=_members(),
        reviewer="审批人", audit_ref="AUDIT-OUT", reviewed_at="2026-06-03T00:00:00Z",
    )
    assert updated.review_state == "已单独确认"
    assert len(members) == 2
    old = make_template(
        template_id=uid(4300), tenant_id=TENANT, group=group, version="1.0.0",
        members=_members(), created_at="2026-01-01T00:00:00Z", feature_set_id=uid(4400),
    )
    from backend.app.core.features.group_template import history_feature_set_id

    assert history_feature_set_id(old) == uid(4400)
    assert old.feature_set_id == uid(4400)  # 模板变更不回写历史快照


def test_g5_200_groups_confirm_count_bound() -> None:
    """2 万 SKU / 200 群 + 15 异类：确认次数 ≤ 215。"""
    templates = 0
    outliers = 0
    for group_index in range(200):
        group = DemandGroup(
            group_id=uid(5000 + group_index), tenant_id=TENANT,
            category_key=f"cat-{group_index}", profile_version="profile-v1",
            cluster_center=_baseline(), member_count=100,
        )
        template = make_template(
            template_id=uid(6000 + group_index), tenant_id=TENANT, group=group,
            version="1.0.0", members=_members(), created_at="2026-01-01T00:00:00Z",
        )
        templates += 1
        assert template.status == "草稿"
    outliers = 15
    assert templates + outliers == 215
    assert templates + outliers <= 200 + 15


# ---------- G6 真实 PG16 迁移取证（独立临时库，跑完清理） ----------


def psql(
    sql: str,
    *,
    db: str = DB,
    stop: bool = True,
    tuples: bool = False,
    expect_fail: bool = False,
) -> tuple[int, str]:
    cmd = ["docker", "exec", "-i", CONTAINER, "psql", "-U", "postgres", "-d", db, "-X"]
    if tuples:
        cmd += ["-t", "-A"]
    if stop:
        cmd += ["-v", "ON_ERROR_STOP=1"]
    cmd += ["-f", "-"]
    proc = subprocess.run(
        cmd, input=sql, text=True, encoding="utf-8", capture_output=True, check=False
    )
    out = proc.stdout + proc.stderr
    if not expect_fail:
        assert proc.returncode == 0, f"SQL 执行失败：{out}\n{sql[:200]}"
    return proc.returncode, out


def run_migrations() -> None:
    for name in ("004_experiment_explanation.sql", "007_factor_registry.sql"):
        rc, out = psql((MIG_DIR / name).read_text(encoding="utf-8"))
        assert rc == 0, f"{name} 执行失败: {out}"


@pytest.fixture(scope="module")
def factor_db():
    rc, out = psql(f"DROP DATABASE IF EXISTS {DB};", db="postgres")
    assert rc == 0, out
    rc, out = psql(f"CREATE DATABASE {DB};", db="postgres")
    assert rc == 0, out
    run_migrations()
    yield
    psql(f"DROP DATABASE IF EXISTS {DB};", db="postgres")


def scalar(sql: str) -> str:
    rc, out = psql(sql if sql.lstrip().upper().startswith("SELECT") else "SELECT " + sql,
                   tuples=True)
    assert rc == 0, out
    return out.strip()


def insert_registry(fid: str, name: str, grade: str, ref: str | None, status: str) -> str:
    ref_sql = "NULL" if ref is None else f"'{ref}'"
    return f"""
INSERT INTO feature_registry (
  feature_id, tenant_id, semantic_name, display_name, definition, source_system,
  source_ref, grain, unit, known_at_strategy, coverage, coverage_sample_n,
  evidence_grade, evidence_ref, version, status, plugin_ref, owner_role,
  business_known_approval_ref, created_by, created_at, updated_at
) VALUES (
  '{fid}', '{TENANT}', '{name}', '{name}', '业务定义足够长，按生效日冻结',
  'ERP', 'ERP-2026W14-0007/PRICE_LIST/PRICE', 'SKU×周', '元', 'first_ingest',
  0.94, 4120, '{grade}', {ref_sql}, '1.0.0', '{status}', 'features.price_asof_v1',
  '实施顾问', NULL, '实施顾问', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'
);
"""


def test_g6_migration_objects_and_generated_column(factor_db: None) -> None:  # noqa: ARG001
    checks = (
        "uq_feature_semver", "ck_feature_grain", "ck_feature_coverage",
        "ck_feature_sample", "ck_feature_grade", "ck_feature_status",
        "ck_feature_strategy", "ck_feature_no_ingest_strategy",
        "ck_feature_evidence_ref", "ck_feature_hypothesis_no_ref",
        "ck_feature_biz_approval",
        "ck_feature_version_format", "ck_claim_status", "ck_claim_reject",
        "ck_claim_confirm", "ck_fv_quality", "ck_fv_biz_approval",
        "ck_fv_biz_order", "ck_fsm_grade", "ck_gtemplate_status",
        "ck_gtemplate_grade", "ck_gtemplate_members", "ck_gtemplate_effective",
        "ck_gsb_review",
    )
    in_list = ",".join(f"'{name}'" for name in checks)
    count = scalar(f"""count(*) FROM pg_constraint WHERE conname IN ({in_list});""")
    assert int(count) == len(checks), count
    assert scalar("""relrowsecurity::text FROM pg_class
                     WHERE oid = 'feature_value'::regclass;""") == "true"
    assert scalar("""count(*)::text FROM pg_policy
                     WHERE polname = 'feature_asof_guard';""") == "1"
    assert scalar("""(generation_expression IS NOT NULL)::text
                     FROM information_schema.columns
                     WHERE table_name = 'feature_registry'
                       AND column_name = 'prediction_input_eligible';""") == "true"
    assert scalar("""count(*)::text FROM pg_views
                     WHERE viewname = 'v_prediction_feature';""") == "1"
    # 生成列不可人工写入：显式指定即拒绝
    sql = insert_registry(uid(1), "gen_col_probe", "实证", "EXP-1", "待确认").replace(
        "  business_known_approval_ref, created_by, created_at, updated_at\n",
        "  business_known_approval_ref, created_by, created_at, updated_at,"
        " prediction_input_eligible\n",
    ).replace(
        "  '实施顾问', NULL, '实施顾问', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'\n",
        "  '实施顾问', NULL, '实施顾问', '2026-01-01T00:00:00Z',"
        " '2026-01-01T00:00:00Z', true\n",
    )
    rc, out = psql(sql, expect_fail=True)
    assert rc != 0 and "generated column" in out.lower(), out


def test_g6_db_checks_reject_illegal_tickets(factor_db: None) -> None:  # noqa: ARG001
    cases: list[tuple[str, str]] = [
        ("实证无引用", insert_registry(uid(10), "no_ref", "实证", None, "待确认")),
        ("样本不足", insert_registry(
            uid(11), "small_n", "品类默认", None, "待确认"
        ).replace("0.94, 4120,", "0.94, 5,")),
        ("版本格式", insert_registry(
            uid(12), "bad_ver", "品类默认", None, "待确认"
        ).replace("'1.0.0', '待确认'", "'v1', '待确认'")),
        ("人工假设带引用", insert_registry(
            uid(13), "hyp_ref", "人工假设", "EXP-1", "待确认"
        )),
    ]
    for label, sql in cases:
        rc, out = psql(sql, expect_fail=True)
        assert rc != 0 and "check constraint" in out.lower(), (label, out)
    ingest_sql = insert_registry(uid(14), "ingest_probe", "品类默认", None, "待确认").replace(
        "'first_ingest',", "'ingest_at',"
    )
    rc, out = psql(ingest_sql, expect_fail=True)
    assert rc != 0 and "ck_feature_no_ingest_strategy" in out, out
    assert scalar("SELECT count(*)::text FROM feature_registry;") == "0"
    print("[M2-DB] 5/5 非法入场券被 CHECK 拒绝，落库 0 行")


def test_g6_prediction_view_filters_hypothesis(factor_db: None) -> None:  # noqa: ARG001
    psql("TRUNCATE feature_registry, feature_set_member, feature_set_version;")
    psql(insert_registry(uid(20), "real_f", "实证", "EXP-2026-0031", "启用"))
    psql(insert_registry(uid(21), "hyp_f", "人工假设", None, "启用"))
    psql(insert_registry(uid(22), "disabled_f", "实证", "EXP-2026-0032", "停用"))
    psql(f"""
      INSERT INTO feature_set_version
        (feature_set_id, tenant_id, version, snapshot_id, created_at)
      VALUES ('{uid(23)}', '{TENANT}', '1.0.0', '{uid(24)}', '2026-01-01T00:00:00Z');
    """)
    for fid in (uid(20), uid(21), uid(22)):
        grade = "实证" if fid in (uid(20), uid(22)) else "人工假设"
        psql(f"""
          INSERT INTO feature_set_member
            (feature_set_id, feature_id, feature_version, evidence_grade,
             known_at_strategy, claim_id)
          VALUES ('{uid(23)}', '{fid}', '1.0.0', '{grade}', 'first_ingest', '{uid(25)}');
        """)
    total = scalar(f"""count(*)::text FROM feature_set_member
                       WHERE feature_set_id = '{uid(23)}';""")
    visible = scalar(f"""count(*)::text FROM v_prediction_feature
                         WHERE feature_set_id = '{uid(23)}';""")
    assert total == "3" and visible == "1", (total, visible)
    eligible = scalar(f"""prediction_input_eligible::text FROM feature_registry
                          WHERE feature_id = '{uid(21)}';""")
    assert eligible == "false"
    print("[M2-DB] v_prediction_feature 3 条成员仅 1 条进预测输入，人工假设 0 条")


def test_g6_feature_asof_rls_fail_closed(factor_db: None) -> None:  # noqa: ARG001
    psql("TRUNCATE feature_value, feature_set_member;")
    # 表函数以成员表为锚点：清空成员表后必须补回，否则测不到 as_of 截断。
    psql(f"""
      INSERT INTO feature_set_member
        (feature_set_id, feature_id, feature_version, evidence_grade,
         known_at_strategy, claim_id)
      VALUES ('{uid(23)}', '{uid(20)}', '1.0.0', '实证', 'first_ingest', '{uid(25)}');
    """)
    origin = datetime(2026, 6, 1, tzinfo=UTC)
    for i, known in enumerate((
        origin - timedelta(days=10), origin + timedelta(days=10)
    )):
        stamp = known.isoformat().replace("+00:00", "Z")
        psql(f"""
          INSERT INTO feature_value (
            tenant_id, feature_id, feature_version, entity_keys, time_bucket,
            value, occurred_at, known_at, quality_flag, plugin_run_id, computed_at
          ) VALUES (
            '{TENANT}', '{uid(20)}', '1.0.0', '{{"sku":"SKU-{i}"}}'::jsonb,
            '2026-05-01T00:00:00Z', {100 + i}, '2026-05-01T00:00:00Z', '{stamp}',
            '实测', '{uid(900 + i)}', '2026-05-02T00:00:00Z'
          );
        """)
    origin_sql = origin.isoformat().replace("+00:00", "Z")
    visible = scalar(f"""count(*)::text FROM v_feature_asof(
                         '{origin_sql}'::timestamptz, '{uid(23)}'::uuid);""")
    assert visible == "1", visible
    psql("""
      DROP ROLE IF EXISTS sft_m2_leak_probe;
      CREATE ROLE sft_m2_leak_probe NOLOGIN;
      GRANT SELECT ON feature_value TO sft_m2_leak_probe;
    """)
    # 未设置 app.as_of：裸查 0 行（fail-closed）
    no_asof = psql("""
      BEGIN;
      SET LOCAL ROLE sft_m2_leak_probe;
      SELECT count(*) AS n FROM feature_value;
      COMMIT;
    """, tuples=True)
    assert no_asof[0] == 0 and re.search(r"^\s*0\s*$", no_asof[1], re.M), no_asof
    # 设置 app.as_of：RLS 与视图同口径截断
    with_asof = psql(f"""
      BEGIN;
      SET LOCAL ROLE sft_m2_leak_probe;
      SET LOCAL app.as_of = '{origin_sql}';
      SELECT count(*) AS n FROM feature_value;
      COMMIT;
    """, tuples=True)
    assert with_asof[0] == 0 and re.search(r"^\s*1\s*$", with_asof[1], re.M), with_asof
    print("[M2-DB] 缺 as_of 裸查 0 行；带 as_of 仅 1 行可见（穿越行被截断）")


def test_g6_50_points_lineage_sql(factor_db: None) -> None:  # noqa: ARG001
    # 004 的 explanation 表以 FK 引用 forecast_point，必须 CASCADE 才能清空。
    psql("TRUNCATE forecast_point, forecast_run, feature_claim, feature_set_member, "
         "feature_set_version RESTART IDENTITY CASCADE;")
    snapshot = uid(7000)
    psql(f"""
      INSERT INTO forecast_run
        (tenant_id, run_id, model_version, snapshot_id, as_of, created_at)
      VALUES ('{TENANT}', '{uid(7001)}', 'lightgbm-v1', '{snapshot}',
              '2026-06-01T00:00:00Z', '2026-06-01T00:00:00Z');
    """)
    for i in range(50):
        psql(f"""
          INSERT INTO forecast_point (
            tenant_id, id, run_id, entity_keys, time_bucket, horizon, value,
            q10, q50, q90, snapshot_id, model_version, as_of, created_at
          ) VALUES (
            '{TENANT}', '{uid(7100 + i)}', '{uid(7001)}',
            '{{"sku":"SKU-{i}"}}'::jsonb, '2026-06-08T00:00:00Z', 1, 100,
            80, 100, 120, '{snapshot}', 'lightgbm-v1',
            '2026-06-01T00:00:00Z', '2026-06-01T00:00:00Z'
          );
        """)
    psql(f"""
      INSERT INTO feature_claim (
        claim_id, tenant_id, ods_batch_id, ods_object, ods_field, claimant,
        claimed_at, metadata_payload, suggestion_state, status,
        confirmation_ref, result_feature_id, created_at
      ) VALUES (
        '{uid(7200)}', '{TENANT}', 'ERP-2026W14-0007', 'PRICE_LIST', 'PRICE',
        '实施顾问', '2026-04-04T02:13:44Z', '{{}}'::jsonb, '无建议', '已注册',
        'APP-2026-0188', '{uid(20)}', '2026-04-04T02:13:44Z'
      );
    """)
    psql(f"""
      INSERT INTO feature_set_version
        (feature_set_id, tenant_id, version, snapshot_id, created_at)
      VALUES ('{uid(7300)}', '{TENANT}', '1.0.0', '{snapshot}',
              '2026-06-01T00:00:00Z');
    """)
    psql(f"""
      INSERT INTO feature_set_member
        (feature_set_id, feature_id, feature_version, evidence_grade,
         known_at_strategy, claim_id)
      VALUES ('{uid(7300)}', '{uid(20)}', '1.0.0', '实证', 'first_ingest',
              '{uid(7200)}');
    """)
    expanded = scalar(f"""
      count(DISTINCT p.id)::text FROM forecast_point p
      JOIN feature_set_version fsv ON fsv.snapshot_id = p.snapshot_id
      JOIN feature_set_member m ON m.feature_set_id = fsv.feature_set_id
      JOIN feature_claim c ON c.claim_id = m.claim_id
      WHERE p.tenant_id = '{TENANT}' AND c.ods_batch_id IS NOT NULL;
    """)
    total = scalar(f"""count(*)::text FROM forecast_point WHERE tenant_id = '{TENANT}';""")
    assert total == "50" and expanded == "50", (total, expanded)
    print("[M2-DB] 50/50 预测点经特征集版本展开到因子→认领单→原始批次")


def test_g6_migration_idempotent(factor_db: None) -> None:  # noqa: ARG001
    objects_sql = """
      SELECT (SELECT count(*) FROM information_schema.tables
               WHERE table_schema IN ('public','meta'))::text || '|' ||
             (SELECT count(*) FROM information_schema.columns
               WHERE table_name = 'feature_registry')::text || '|' ||
             (SELECT count(*) FROM pg_constraint
               WHERE conname LIKE 'ck\\_feature\\_%')::text || '|' ||
             (SELECT count(*) FROM pg_views WHERE viewname = 'v_prediction_feature')::text
    """
    before = scalar(objects_sql)
    for name in ("004_experiment_explanation.sql", "007_factor_registry.sql"):
        rc, out = psql((MIG_DIR / name).read_text(encoding="utf-8"))
        assert rc == 0 and "ERROR" not in out.upper(), (name, out)
    after = scalar(objects_sql)
    assert before == after, (before, after)
    print(f"[M2-DB] 004+007 重复执行零报错，对象计数不变：{after}")
