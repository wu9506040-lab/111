"""全局 pytest 测试隔离配置：在测试收集前即将 PLATFORM_DB_PATH 切至临时目录，确保 --collect-only 与全量 pytest 对 var/platform.db 零写入。"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

_TEST_TMP_DIR: Path | None = None
_GOLDEN_DB_PATH: Path | None = None
_PREV_DB_PATH: str | None = None
_PREV_DB_URL: str | None = None


def pytest_configure(config: pytest.Config) -> None:
    """在任何测试模块导入之前切换数据库路径并隔离外部 LLM 密钥，杜绝测试误触发外部计费或触碰生产库。"""
    global _TEST_TMP_DIR, _GOLDEN_DB_PATH, _PREV_DB_PATH, _PREV_DB_URL
    _PREV_DB_PATH = os.environ.get("PLATFORM_DB_PATH")
    _PREV_DB_URL = os.environ.get("DATABASE_URL")
    _TEST_TMP_DIR = Path(tempfile.mkdtemp(prefix="smart_mfg_pytest_"))
    _GOLDEN_DB_PATH = _TEST_TMP_DIR / "golden_template.db"
    os.environ["PLATFORM_DB_PATH"] = str(_GOLDEN_DB_PATH)
    os.environ.pop("DATABASE_URL", None)
    os.environ["LLM_API_KEY"] = ""
    os.environ["DASHSCOPE_API_KEY"] = ""


def pytest_unconfigure(config: pytest.Config) -> None:
    """测试结束后恢复环境变量并清理临时测试库目录。"""
    global _TEST_TMP_DIR, _GOLDEN_DB_PATH
    if _PREV_DB_PATH is None:
        os.environ.pop("PLATFORM_DB_PATH", None)
    else:
        os.environ["PLATFORM_DB_PATH"] = _PREV_DB_PATH
    if _PREV_DB_URL is not None:
        os.environ["DATABASE_URL"] = _PREV_DB_URL
    if _TEST_TMP_DIR is not None:
        shutil.rmtree(_TEST_TMP_DIR, ignore_errors=True)
        _TEST_TMP_DIR = None
        _GOLDEN_DB_PATH = None


def _clear_runtime_caches() -> None:
    """清空进程内只读缓存，避免不同用例间读取到上个用例的缓存结果。"""
    from backend.app.db import cache as db_cache

    with db_cache._LOCK:
        db_cache._STORE.clear()
        db_cache._LOCAL_WRITE_VERSION += 1


@pytest.fixture(scope="session", autouse=True)
def _bootstrap_isolated_test_db():
    """在临时隔离库中执行一次幂等初始化，并收敛为干净只读黄金模板库。"""
    import sqlite3

    from backend.app.main import ensure_platform_ready

    assert _GOLDEN_DB_PATH is not None
    os.environ["PLATFORM_DB_PATH"] = str(_GOLDEN_DB_PATH)
    ensure_platform_ready()
    # 将 WAL 日志刷回主库文件并切回 DELETE 模式，确保单文件复制完整无残留
    conn = sqlite3.connect(str(_GOLDEN_DB_PATH), timeout=30.0)
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.commit()
    finally:
        conn.close()
    yield


@pytest.fixture(autouse=True)
def _isolate_per_test_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """为每个测试函数在 ~2ms 内克隆一份全新独立的 SQLite 库，彻底杜绝跨用例数据污染与 database is locked。"""
    assert _GOLDEN_DB_PATH is not None and _GOLDEN_DB_PATH.is_file()
    case_db = tmp_path / "platform_test.db"
    shutil.copy2(_GOLDEN_DB_PATH, case_db)
    monkeypatch.setenv("PLATFORM_DB_PATH", str(case_db))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    _clear_runtime_caches()
    yield
    _clear_runtime_caches()


@pytest.fixture()
def isolated_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """为单个集成测试用例提供全新隔离的 SQLite 库与 FastAPI TestClient。"""
    from fastapi.testclient import TestClient

    from backend.app.db import security
    from backend.app.main import app

    assert _GOLDEN_DB_PATH is not None and _GOLDEN_DB_PATH.is_file()
    db_file = tmp_path / "isolated_case.db"
    shutil.copy2(_GOLDEN_DB_PATH, db_file)
    monkeypatch.setenv("PLATFORM_DB_PATH", str(db_file))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    _clear_runtime_caches()
    admin_token = security.issue_session_token("U-ADMIN", "admin", "管理层")
    with TestClient(app, headers={"X-Platform-Token": admin_token}) as client:
        yield client, db_file
