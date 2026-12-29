"""Wave 61 Phase 4 (全部 17 项 P3 精细化收尾与多行业产品化) 永久回归门禁测试。"""

from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_APP = REPO_ROOT / "backend" / "app"
FRONTEND_SRC = REPO_ROOT / "frontend" / "src"


def test_phase4a_timezone_dialect_cache_lru_and_magic_number():
    from backend.app.db import adapter, cache

    # #064: cn_today() uses UTC+8
    assert callable(adapter.cn_today)
    conn_src = (BACKEND_APP / "db" / "connection.py").read_text(encoding="utf-8")
    assert "date.today()" not in conn_src and "cn_today()" in conn_src

    # #066: lot_lifecycle reuses get_as_of_date_obj directly
    ll_src = (BACKEND_APP / "services" / "lot_lifecycle.py").read_text(encoding="utf-8")
    assert "SELECT as_of_date FROM enterprise_config" not in ll_src

    # #067: ADD COLUMN rewrite only applies to ALTER TABLE statements
    assert "IF NOT EXISTS" not in adapter.translate_sql_for_pg("SELECT 'ADD COLUMN foo' AS note")
    assert "ADD COLUMN IF NOT EXISTS" in adapter.translate_sql_for_pg("ALTER TABLE skus ADD COLUMN foo TEXT")

    # #068: _FAST_META uses OrderedDict LRU eviction
    assert isinstance(cache._FAST_META, OrderedDict)
    assert "popitem(last=False)" in (BACKEND_APP / "db" / "cache.py").read_text(encoding="utf-8")

    # #069: migrations.py no longer uses magic 0.38 gross_margin heuristic
    mig_src = (BACKEND_APP / "db" / "migrations.py").read_text(encoding="utf-8")
    assert "ABS(gross_margin - 0.38)" not in mig_src


def test_phase4b_password_policy_admin_guard_audit_and_prompt_ssot(monkeypatch: pytest.MonkeyPatch):
    from backend.app.agent import agno_harness, orchestrator, prompt_ssot
    from backend.app.api import auth_guard
    from backend.app.db import security

    # #134: password reuse rejected & production enforces >=10 chars + alphanumeric + blacklist
    with pytest.raises(ValueError, match="原密码"):
        security._validate_password_policy("SamePass123", old_password="SamePass123")
    monkeypatch.setenv("PLATFORM_ENV", "production")
    with pytest.raises(ValueError, match="10"):
        security._validate_password_policy("short1")
    with pytest.raises(ValueError, match="弱口令"):
        security._validate_password_policy("1234567890")
    # Valid strong prod password passes
    security._validate_password_policy("StrongPass2026!")

    # #135: last active 管理层 guard present in security.py
    sec_src = (BACKEND_APP / "db" / "security.py").read_text(encoding="utf-8")
    assert "至少保留 1 个活跃的「管理层」账号" in sec_src
    assert "禁止停用当前操作者自身账号" in sec_src

    # #136: RBAC audit failure logged at warning level with failure counter
    ag_src = (BACKEND_APP / "api" / "auth_guard.py").read_text(encoding="utf-8")
    assert hasattr(auth_guard, "_AUDIT_WRITE_FAILURES")
    assert "_LOG.warning(" in ag_src

    # #137: _sanitize_context strips default sku_id on /demand /sop /config unless explicit
    cleaned = agno_harness._sanitize_context({"route": "/demand", "sku_id": "SKU-1002"}, "本月全厂整体交付率如何？", [])
    assert "sku_id" not in cleaned
    kept = agno_harness._sanitize_context(
        {"route": "/demand", "sku_id": "SKU-1002", "explicit_sku_selected": True},
        "看下这个",
        [],
    )
    assert kept.get("sku_id") == "SKU-1002"

    # #138: prompt_ssot shared by both orchestrator and agno_harness
    assert len(prompt_ssot.SHARED_CORE_REDLINES) >= 5
    assert prompt_ssot.SHARED_CORE_REDLINES[0] in orchestrator.SYSTEM_PROMPT
    assert prompt_ssot.SHARED_CORE_REDLINES[0] in agno_harness.AGNO_INSTRUCTIONS


def test_phase4c_frontend_multi_industry_productization():
    # #195: AiSidebar welcome removes hardcoded 六仓 / 12 条产线
    ai_src = (FRONTEND_SRC / "components" / "AiSidebar.tsx").read_text(encoding="utf-8")
    assert "全网六仓库存效期、12 条产线（L1–L12）" not in ai_src

    # #196: ApsPage removes hardcoded food famOrder array
    aps_src = (FRONTEND_SRC / "pages" / "ApsPage.tsx").read_text(encoding="utf-8")
    assert "const famOrder = ['糕点'" not in aps_src

    # #197: ApsFoodEconDrawer uses useTerminology & '待配置' tariff fallback
    econ_src = (FRONTEND_SRC / "components" / "aps" / "ApsFoodEconDrawer.tsx").read_text(encoding="utf-8")
    assert "useTerminology" in econ_src and "待配置" in econ_src

    # #198: ApsEnterpriseConstraintsPanel & globalSimHelpers use dynamic baseUom
    ec_src = (FRONTEND_SRC / "components" / "ApsEnterpriseConstraintsPanel.tsx").read_text(encoding="utf-8")
    assert "useUnitConfig" in ec_src and "SUB-DG-PACK" not in ec_src
    gs_src = (FRONTEND_SRC / "components" / "sim" / "globalSimHelpers.ts").read_text(encoding="utf-8")
    assert "baseUom =" in gs_src

    # #199: no hardcoded demo IDs in modal/bar defaults
    assert "'SKU-1002'" not in (FRONTEND_SRC / "components" / "aps" / "CtpEvaluatorModal.tsx").read_text(encoding="utf-8")
    assert "L7 备用高速包装线" not in (FRONTEND_SRC / "components" / "aps" / "ApsCapacityModals.tsx").read_text(encoding="utf-8")

    # #200: OnboardingWizardPage uses useAsOfDate instead of hardcoded '2027-01-04'
    ob_src = (FRONTEND_SRC / "pages" / "OnboardingWizardPage.tsx").read_text(encoding="utf-8")
    assert "useAsOfDate()" in ob_src and "useState('2027-01-04')" not in ob_src
