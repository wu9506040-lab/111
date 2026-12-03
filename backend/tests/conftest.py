"""pytest 测试辅助：统一从项目根目录导入 backend.*，并提供 PG16 取证用的持久 psql 会话。"""

from __future__ import annotations

import atexit
import re
import shlex
import subprocess
import sys
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parents[2])
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

PG_CONTAINER = "sft-pg16"

# 每个 (user, db) 复用一个长驻 psql 进程：docker exec 的进程启动开销（~1.4s/次）
# 才是真库取证慢的主因，而不是 SQL 本身。用 \echo 标记做请求-响应分隔。
_sessions: dict[tuple[str, str], subprocess.Popen[str]] = {}
_msg_id = 0
_DROP_DB_RE = re.compile(r"\bDROP\s+DATABASE\s+(?:IF\s+EXISTS\s+)?([A-Za-z0-9_]+)", re.I)


def close_pg_session(db: str, user: str = "postgres") -> None:
    """关闭指定库的会话；DROP DATABASE 前必须调用，否则连接占用导致删库失败。"""
    proc = _sessions.pop((user, db), None)
    if proc is None:
        return
    try:
        if proc.stdin is not None and not proc.stdin.closed:
            proc.stdin.close()
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.terminate()
        proc.wait(timeout=10)


@atexit.register
def _close_all_pg_sessions() -> None:
    for (user, db) in list(_sessions):
        close_pg_session(db, user)


def _get_session(db: str, user: str) -> subprocess.Popen[str]:
    key = (user, db)
    proc = _sessions.get(key)
    if proc is not None and proc.poll() is None:
        return proc
    _sessions.pop(key, None)
    proc = subprocess.Popen(
        # 在容器内把 stderr 并入 stdout：Docker CLI 分别转发两条流时会重排，
        # 导致 \echo 标记先于 ERROR 到达、报错被错记到下一次调用。
        # stdbuf 强制行缓冲，保证标记与结果按产生顺序到达。
        ["docker", "exec", "-i", PG_CONTAINER, "sh", "-c",
         "exec stdbuf -oL -eL psql -U " + shlex.quote(user) + " -d " + shlex.quote(db)
         + " -X -q -t -A 2>&1"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    _sessions[key] = proc
    return proc


def psql(
    sql: str,
    *,
    db: str = "postgres",
    user: str = "postgres",
    stop: bool = True,
    tuples: bool = False,
) -> tuple[int, str]:
    """与旧版 docker exec psql 完全同语义的取证入口，但复用长驻会话。

    返回值 (returncode, stdout+stderr) 语义不变：无 SQL 错误时 rc=0，
    有 ERROR 时 rc 非 0；输出仍为 psql 原生文本，供原有断言逐字比对。
    ``stop`` / ``tuples`` 保留兼容参数：会话已统一 -t -A，错误由输出判定。
    """
    global _msg_id
    del tuples

    # 删库前先断开该库的连接，否则 DROP DATABASE 会因其他会话占用而失败。
    dropped = _DROP_DB_RE.search(sql)
    if dropped:
        close_pg_session(dropped.group(1), user)

    proc = _get_session(db, user)
    _msg_id += 1
    marker = f"__SFT_PSQL_DONE_{_msg_id}__"
    assert proc.stdin is not None and proc.stdout is not None
    # 旧版每次 psql -f - 在 EOF 会提交末尾未带分号的语句；长驻会话必须显式补
    # 一个空语句来冲掉可能的待提交缓冲，否则下一条 SQL 会被拼进这条语句。
    proc.stdin.write(sql + "\n;\n\\echo " + marker + "\n")
    proc.stdin.flush()

    chunks: list[str] = []
    while True:
        line = proc.stdout.readline()
        if not line or line.strip() == marker:
            break
        chunks.append(line)
    out = "".join(chunks)
    # 旧版 ON_ERROR_STOP=1 时报错返回非 0；stop=False 时即使报错也返回 0。
    rc = 3 if stop and re.search(r"^ERROR:", out, re.M) else 0
    return rc, out
