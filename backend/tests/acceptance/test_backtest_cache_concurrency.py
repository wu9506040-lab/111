"""回测缓存并发 KeyError 修复验收：老板看板冷 as_of 的 500。

复现条件见 `老板总览-T3实现说明.md` §四环境备注：`GET /v1/board/overview`
四并发调 ForecastOrchestrator；`_BACKTEST_POINT_CACHE.pop(next(iter(cache)))`
与赋值原不在同一临界区，两线程拿到同一 FIFO victim → 先 pop 者成功、
后 pop 者 KeyError → 500。

本文件起 12 线程构造该交错，验证：无 KeyError、缓存不超上限、结果与串行
基准逐值一致；并验证 fit 在锁外（不把四路并发退化成串行）、缓存 FIFO/
上限语义未变。
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

import backend.app.services.forecast_orchestrator as fo
from backend.app.plugins.models.base import Observation, Series, visible_observations
from backend.app.plugins.models.naive_plugin import NaivePlugin

UTC = timezone.utc
BASE = datetime(2023, 1, 1, tzinfo=UTC)
HORIZONS = (1, 2, 4, 8)
THREAD_COUNT = 12


class _RacyDict(dict):
    """放大竞态窗口：pop 前让出 GIL；读写语义与普通 dict 完全一致。"""

    def pop(self, *args: Any, **kwargs: Any) -> Any:
        time.sleep(0.003)
        return super().pop(*args, **kwargs)


def _series(count: int = 140) -> Series:
    return Series(
        series_id="RACE",
        observations=tuple(
            Observation(
                occurred_at=BASE + timedelta(days=index),
                value=1000.0 if index % 7 == 0 else 0.0,
                known_at=BASE + timedelta(days=index),
            )
            for index in range(count)
        ),
    )


def _fixture(series: Series) -> tuple[list[datetime], tuple[Observation, ...]]:
    known = series.observations[-1].known_at
    assert known is not None
    as_of = known + timedelta(days=5)
    return (
        list(fo._calibration_origins(series, as_of, HORIZONS, count=24)),
        visible_observations(series, as_of),
    )


def _collect(
    orchestrator: fo.ForecastOrchestrator,
    series: Series,
    visible: tuple[Observation, ...],
    origin: datetime,
) -> dict[int, list[float]]:
    return orchestrator._collect_backtest_errors_by_h(
        series, visible, (origin,), HORIZONS, ("naive",), {"naive": 1.0}
    )


def test_concurrent_backtest_cache_no_keyerror(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """12 线程同时走 miss → FIFO 淘汰 → 写入：无异常且结果与串行一致。"""
    monkeypatch.setattr(fo, "_BACKTEST_POINT_CACHE", _RacyDict())
    monkeypatch.setattr(fo, "_BACKTEST_CACHE_LIMIT", 1)
    series = _series()
    origins, visible = _fixture(series)
    assert len(origins) >= THREAD_COUNT
    orchestrator = fo.ForecastOrchestrator(plugins={"naive": NaivePlugin()})

    start = threading.Barrier(THREAD_COUNT)
    failures: list[Exception] = []
    results: dict[int, dict[int, list[float]]] = {}

    def worker(index: int) -> None:
        try:
            start.wait()
            results[index] = _collect(orchestrator, series, visible, origins[index])
        except Exception as exc:  # noqa: BLE001 -- 测试需收集全部线程的异常
            failures.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(THREAD_COUNT)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not failures, f"并发回测抛异常（原 bug 为 KeyError）: {failures!r}"
    assert len(results) == THREAD_COUNT
    for index, result in results.items():
        # 串行基准逐值一致：并发安全修复不得改变任何预测/回测数字。
        assert result == _collect(orchestrator, series, visible, origins[index])
    assert len(fo._BACKTEST_POINT_CACHE) <= 1


def test_fit_runs_outside_cache_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    """fit 必须在缓存锁之外；若被包进锁，两线程无法同时进入 fit。"""
    monkeypatch.setattr(fo, "_BACKTEST_POINT_CACHE", {})
    monkeypatch.setattr(fo, "_BACKTEST_CACHE_LIMIT", 20_000)
    series = _series()
    origins, visible = _fixture(series)
    origins = origins[:2]
    assert len(origins) == 2

    both_in_fit = threading.Barrier(2)
    entered: list[int] = []
    entered_lock = threading.Lock()

    class _BarrierPlugin(NaivePlugin):
        def fit(self, train_spec: Any, config: Any) -> Any:
            both_in_fit.wait(timeout=3)
            with entered_lock:
                entered.append(1)
            return super().fit(train_spec, config)

    orchestrator = fo.ForecastOrchestrator(plugins={"naive": _BarrierPlugin()})
    threads = [
        threading.Thread(
            target=lambda index=index: _collect(orchestrator, series, visible, origins[index])
        )
        for index in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    # 若 fit 在锁内，第二个线程阻塞在锁上，barrier 超时，entered 为空。
    assert len(entered) == 2, "fit 被包进缓存锁，四路并发会退化为串行"


def test_cache_fifo_and_limit_semantics_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """只加线程安全：FIFO 淘汰、上限、按 cache_key 命中语义保持原样。"""
    cache: dict[Any, Any] = {}
    monkeypatch.setattr(fo, "_BACKTEST_POINT_CACHE", cache)
    monkeypatch.setattr(fo, "_BACKTEST_CACHE_LIMIT", 2)
    series = _series()
    origins, visible = _fixture(series)
    origins = origins[:3]
    assert len(origins) == 3

    class _CountingPlugin(NaivePlugin):
        def __init__(self) -> None:
            self.fit_calls = 0

        def fit(self, train_spec: Any, config: Any) -> Any:
            self.fit_calls += 1
            return super().fit(train_spec, config)

    plugin = _CountingPlugin()
    orchestrator = fo.ForecastOrchestrator(plugins={"naive": plugin})
    for origin in origins:
        _collect(orchestrator, series, visible, origin)
    assert len(cache) == 2
    assert plugin.fit_calls == 3

    # 第一个 origin 已被 FIFO 淘汰，再次调用必须重新 fit；命中语义未串味。
    _collect(orchestrator, series, visible, origins[0])
    assert plugin.fit_calls == 4
    assert len(cache) == 2
