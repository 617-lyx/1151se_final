"""
共用功能：資料庫連線（帳號與三個模組共用）

連到雲端資料庫要好幾次網路往返（約 2 秒），所以連線用完不關閉，留給下一個請求使用。

    with get_conn() as conn, conn.cursor() as cur: ...

- 區塊正常結束就 commit、發生例外就 rollback，再把連線放回來重複使用
- 沒有閒置連線時直接開新的，不會排隊等待；最多保留 MAX_IDLE 條閒置連線，多的關閉
- 雲端資料庫閒置一段時間會自動休眠並切斷連線，所以取用前會先確認連線還活著，壞掉就換一條
"""
import os
import select
import threading
import time
from contextlib import contextmanager

import psycopg2
from psycopg2.extensions import STATUS_READY
from psycopg2.extras import RealDictCursor

MAX_IDLE = 5            # 最多保留幾條閒置連線
MAX_IDLE_SECONDS = 240  # 閒置超過 4 分鐘就不再使用（雲端資料庫閒置約 5 分鐘會休眠）
CHECK_AFTER = 30        # 閒置超過 30 秒，使用前先送一個簡單查詢確認

_idle: list = []        # [(連線, 放回來的時間)]，最近用過的在最後面
_lock = threading.Lock()


def _close(conn):
    try:
        conn.close()
    except Exception:
        pass


def _alive(conn, idle_seconds: float) -> bool:
    if conn.closed or idle_seconds > MAX_IDLE_SECONDS:
        return False
    try:
        # 閒置中的連線不該有資料可讀；有的話代表伺服器已經切斷
        if select.select([conn], [], [], 0)[0]:
            return False
        if idle_seconds > CHECK_AFTER:
            conn.autocommit = True      # 不開交易，只多一次網路往返
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
            conn.autocommit = False
        return True
    except (psycopg2.Error, OSError, ValueError):
        return False


def _take():
    while True:
        with _lock:
            if not _idle:
                break
            conn, since = _idle.pop()
        if _alive(conn, time.monotonic() - since):
            return conn
        _close(conn)
    return psycopg2.connect(os.getenv("DATABASE_URL"), cursor_factory=RealDictCursor)


def _give_back(conn):
    if not conn.closed and conn.status == STATUS_READY:
        with _lock:
            if len(_idle) < MAX_IDLE:
                _idle.append((conn, time.monotonic()))
                return
    _close(conn)


@contextmanager
def get_conn():
    conn = _take()
    try:
        with conn:
            yield conn
    finally:
        _give_back(conn)


def close_idle():
    """關閉所有閒置連線（伺服器結束時使用）。"""
    with _lock:
        conns = [c for c, _ in _idle]
        _idle.clear()
    for c in conns:
        _close(c)
