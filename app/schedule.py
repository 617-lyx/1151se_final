"""
模組三：志願排課模組

功能
- 須登入才能使用（頁面未登入顯示請先登入；/api/schedule/* 未登入回 401）
- 教師（role == 'teacher'）登記課程時段與教室志願（第一志願必填，最多 MAX_PREFERENCES 個），
  只能新增／修改／刪除自己的課程
- 課程可為「單次」或「每週重複」（course_date 起每 7 天一次，直到 repeat_until）
- 上課時間以學校節次為單位（PERIODS：x y a b c d z e f g h i j k l m）；
  勾選不連續的節次時自動拆成多門課（例如 ab、e 各一門）
- 管理員（role == 'admin'）可管理所有課程、指派老師、手動指定排定教室
- 授課老師與管理員可以把某一次上課設為停課並填寫原因，也可以恢復；停課時教室仍保留，不開放借用

資料表（啟動時由 ensure_schema() 自動建立，可重複執行；SQL 另存於 db/module3_schedule.sql）
- courses：課程與排定結果（assigned_room_id / status / assigned_rank）
- course_preferences：教室志願（course_id, rank, room_id）
- course_enrollments：學生選課（course_id, student_id, 加選當下的時間／教室快照）
- course_departments：開課系所（course_id, department），系所清單見 DEPARTMENTS
- course_limits：老師設定的選課人數上限（course_id, max_students），沒有資料 = 以教室容量為準
- course_cancellations：單次停課（course_id, class_date, reason），刪除該筆 = 恢復上課
- 只讀取共用的 users / rooms / bookings，不更動其欄位

學生（role == 'user'）可加選／退選已排定教室的課程，並查看、列印自己的週課表，或匯出行事曆檔（.ics）；
加選時後端檢查重複、時間衝突（含每週重複）與人數上限（老師設定的上限與教室容量取較小者）

教室是否可用 = 該時段沒有「已排定的其他課程」，也沒有模組二「已核准／借出中」的借用
"""
from pathlib import Path
from datetime import date, datetime, time, timedelta, timezone
from typing import List, Optional

import psycopg2.errors
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

try:
    from app.db import get_conn
except ImportError:
    from db import get_conn

router = APIRouter()

BASE_DIR = Path(__file__).resolve().parent
TEMPLATE_DIR = BASE_DIR / "templates" if (BASE_DIR / "templates").exists() else BASE_DIR.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATE_DIR))

MAX_PREFERENCES = 3            # 志願數上限（資料表不限制，要擴充只改這裡）
# 學校節次（依時間先後排列）：上課時間一律以節次為單位
PERIODS = [
    ("x", time(6, 10), time(7, 0)),   ("y", time(7, 10), time(8, 0)),
    ("a", time(8, 10), time(9, 0)),   ("b", time(9, 10), time(10, 0)),
    ("c", time(10, 10), time(11, 0)), ("d", time(11, 10), time(12, 0)),
    ("z", time(12, 10), time(13, 0)),
    ("e", time(13, 30), time(14, 20)), ("f", time(14, 30), time(15, 20)),
    ("g", time(15, 30), time(16, 20)), ("h", time(16, 30), time(17, 20)),
    ("i", time(17, 30), time(18, 20)), ("j", time(18, 30), time(19, 20)),
    ("k", time(19, 30), time(20, 20)), ("l", time(20, 30), time(21, 20)),
    ("m", time(21, 30), time(22, 20)),
]
PERIOD_INDEX = {code: i for i, (code, _, _) in enumerate(PERIODS)}
DAY_START = PERIODS[0][1]      # 06:10，可排課時間範圍（與週日曆顯示範圍一致）
DAY_END = PERIODS[-1][2]       # 22:20
MAX_REPEAT_DAYS = 366          # 每週重複課程最長期間
MAX_SEAT_LIMIT = 999           # 老師可設定的選課人數上限最大值
ASSIGN_LOCK_KEY = 30001        # 排定教室時使用的 advisory lock，避免同時排定造成重複佔用（模組二核准借用也用這個鎖）
ENROLL_LOCK_KEY = 30002        # 加選時以 (ENROLL_LOCK_KEY, student_id) 上鎖，同一位學生的加選依序處理


def require_login(request: Request):
    user = request.session.get("user")
    if not user:
        raise HTTPException(401, "請先登入")
    return user


def require_admin(request: Request):
    user = require_login(request)
    if user.get("role") != "admin":
        raise HTTPException(403, "權限不足：僅管理員可執行此操作")
    return user


def require_editor(request: Request):
    """教師或管理員才能登記／修改課程。"""
    user = require_login(request)
    if user.get("role") not in ("teacher", "admin"):
        raise HTTPException(403, "權限不足：僅教師或管理員可登記課程")
    return user


def require_student(request: Request):
    """只有學生（role == 'user'）可以選課。"""
    user = require_login(request)
    if user.get("role") != "user":
        raise HTTPException(403, "權限不足：僅學生可以選課")
    return user


def is_admin(user) -> bool:
    return user.get("role") == "admin"


# ---------------------------------------------------------------------------
# 資料表建立
# ---------------------------------------------------------------------------
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS courses (
    id               SERIAL PRIMARY KEY,
    teacher_id       INT NOT NULL REFERENCES users(id),
    course_name      VARCHAR(100) NOT NULL,
    course_date      DATE NOT NULL,
    start_time       TIME NOT NULL,
    end_time         TIME NOT NULL,
    repeat_weekly    BOOLEAN NOT NULL DEFAULT false,
    repeat_until     DATE,
    note             TEXT,
    status           VARCHAR(20) NOT NULL DEFAULT 'pending',
    assigned_room_id INT REFERENCES rooms(id) ON DELETE SET NULL,
    assigned_rank    SMALLINT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT courses_time_chk   CHECK (end_time > start_time),
    CONSTRAINT courses_status_chk CHECK (status IN ('pending', 'assigned', 'unassignable')),
    CONSTRAINT courses_repeat_chk CHECK (
        (repeat_weekly AND repeat_until IS NOT NULL AND repeat_until >= course_date)
        OR (NOT repeat_weekly AND repeat_until IS NULL)
    )
);

CREATE TABLE IF NOT EXISTS course_preferences (
    course_id INT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    rank      SMALLINT NOT NULL CHECK (rank >= 1),
    room_id   INT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
    PRIMARY KEY (course_id, rank),
    UNIQUE (course_id, room_id)
);

CREATE INDEX IF NOT EXISTS idx_courses_date      ON courses (course_date);
CREATE INDEX IF NOT EXISTS idx_courses_room_date ON courses (assigned_room_id, course_date);
CREATE INDEX IF NOT EXISTS idx_courses_teacher   ON courses (teacher_id);

CREATE TABLE IF NOT EXISTS course_enrollments (
    id                SERIAL PRIMARY KEY,
    course_id         INT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    student_id        INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    snap_course_date  DATE NOT NULL,
    snap_repeat_until DATE,
    snap_start_time   TIME NOT NULL,
    snap_end_time     TIME NOT NULL,
    snap_room_id      INT,
    CONSTRAINT course_enrollments_uniq UNIQUE (course_id, student_id)
);

CREATE INDEX IF NOT EXISTS idx_enroll_student ON course_enrollments (student_id);

CREATE TABLE IF NOT EXISTS course_departments (
    course_id  INT PRIMARY KEY REFERENCES courses(id) ON DELETE CASCADE,
    department VARCHAR(60) NOT NULL
);

CREATE TABLE IF NOT EXISTS course_limits (
    course_id    INT PRIMARY KEY REFERENCES courses(id) ON DELETE CASCADE,
    max_students INT NOT NULL CHECK (max_students >= 1)
);

CREATE TABLE IF NOT EXISTS course_cancellations (
    course_id    INT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    class_date   DATE NOT NULL,
    reason       VARCHAR(200),
    cancelled_by INT REFERENCES users(id) ON DELETE SET NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (course_id, class_date)
);
"""


# ---------------------------------------------------------------------------
# 開課系所（依暨大官網「學術單位」https://www.ncnu.edu.tw/p/412-1000-318.php 建立；
# 不含特色研究中心與暨大附中）
# ---------------------------------------------------------------------------
DEPARTMENTS = [
    ("人文學院", [
        "人文學院", "中國語文學系", "外國語文學系", "社會政策與社會工作學系", "公共行政與政策學系",
        "歷史學系", "東南亞學系", "華語文教學碩士學位學程", "非營利組織經營管理碩士學位學程",
        "原住民文化產業與社會工作學士學位學程原住民族專班", "文化創意與社會行銷碩士學位學程",
        "長期照顧經營管理碩士在職學位學程",
    ]),
    ("管理學院", [
        "管理學院", "國際企業學系", "經濟學系", "資訊管理學系", "財務金融學系",
        "觀光休閒與餐旅管理學系", "管理學院學士班",
        "管理學院商業管理及資訊科技創新應用全英語碩士學位學程", "新興產業策略與發展碩士學位學程",
        "區域發展重點產業碩士專班", "經營管理碩士學位學程在職專班", "新興產業策略與發展博士學位學程",
    ]),
    ("科技學院", [
        "科技學院", "土木工程學系", "資訊工程學系", "電機工程學系", "應用化學系",
        "應用材料及光電工程學系", "科技學院學士班", "人工智慧與機器人碩士學位學程",
        "智慧精準農業產學研發博士學位學程", "智慧半導體及綠色科技國際碩士學位學程",
    ]),
    ("教育學院", [
        "教育學院", "國際文教與比較教育學系", "教育政策與行政學系", "諮商心理與人力資源發展學系",
        "課程教學與科技研究所", "終身學習與人力資源發展碩士學位學程", "心理健康與諮詢碩士在職學位學程",
        "教育學院學士班", "心理健康與輔導諮商碩士在職進修新加坡境外專班", "家庭教育研究中心",
    ]),
    ("水沙連學院", ["水沙連學院", "地方創生與跨域治理碩士學位學程"]),
    ("護理暨健康福祉學院", [
        "護理暨健康福祉學院", "護理學系", "高齡健康與長期照顧管理學士學位學程原住民族專班",
        "學士後護理學系", "智慧健康管理碩士在職學位學程", "護理系暨健康福祉學院第三人生大學",
        "健康福祉科技學士學位學程",
    ]),
    ("智慧暨永續農業專班", ["智慧暨永續農業學士學位學程"]),
    ("智慧工程相關學系", [
        "半導體工程與智慧科技學系", "智慧機械學系", "智慧製造與系統管理學系", "智慧車輛學系",
        "智慧電能科技學系",
    ]),
    ("通識教育中心", ["通識教育中心", "體育組"]),
]
DEPARTMENT_COLLEGE = {d: college for college, depts in DEPARTMENTS for d in depts}


def ensure_schema():
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(SCHEMA_SQL)
        # 排定教室被模組一刪除（ON DELETE SET NULL）的課程，改回待排定
        cur.execute(
            """UPDATE courses SET status = 'pending', assigned_rank = NULL, updated_at = now()
               WHERE status = 'assigned' AND assigned_room_id IS NULL"""
        )
        # 改用節次後：舊課程的時間若沒有對齊節次，換成最接近的節次（已對齊的不會再動，可重複執行）
        cur.execute("SELECT id, start_time, end_time FROM courses")
        for row in cur.fetchall():
            if period_range(row["start_time"], row["end_time"]):
                continue
            s, e = snap_to_periods(row["start_time"], row["end_time"])
            cur.execute(
                "UPDATE courses SET start_time = %s, end_time = %s, updated_at = now() WHERE id = %s",
                (s, e, row["id"]),
            )


# ---------------------------------------------------------------------------
# 時段重疊判斷（同時支援單次與每週重複課程）
#
# 一門課的上課日期 = course_date + 7k（k ≥ 0），且 ≤ end_date
#   end_date = repeat_until（每週重複）或 course_date（單次）
# 兩個時段會撞到 ⇔ 星期幾相同、日期區間有交集、時間重疊（頭尾相接不算重疊）
# ---------------------------------------------------------------------------
def make_slot(course_date: date, repeat_until: Optional[date], start_time: time, end_time: time) -> dict:
    return {
        "d_start": course_date,
        "d_end": repeat_until or course_date,
        "dow": course_date.isoweekday() % 7,   # 與 PostgreSQL EXTRACT(DOW) 相同：週日 = 0
        "s": start_time,
        "e": end_time,
    }


def slot_of(course) -> dict:
    return make_slot(course["course_date"], course["repeat_until"], course["start_time"], course["end_time"])


# 課程 c 與參數時段重疊的條件（搭配 make_slot 的具名參數）
COURSE_OVERLAP_SQL = """
    c.course_date <= %(d_end)s
    AND COALESCE(c.repeat_until, c.course_date) >= %(d_start)s
    AND EXTRACT(DOW FROM c.course_date) = %(dow)s
    AND c.start_time < %(e)s AND c.end_time > %(s)s
"""


def room_blockers(cur, room_id: int, slot: dict, exclude_course_id: Optional[int] = None) -> dict:
    """回傳在該教室、該時段會造成衝突的「已排定課程」與模組二「已核准／借出中借用」。"""
    params = dict(slot, room_id=room_id, exclude=exclude_course_id or 0)
    cur.execute(
        f"""
        SELECT c.id, c.course_name, c.course_date, c.repeat_until, c.start_time, c.end_time,
               u.name AS teacher_name
        FROM courses c
        JOIN users u ON u.id = c.teacher_id
        WHERE c.status = 'assigned'
          AND c.assigned_room_id = %(room_id)s
          AND c.id <> %(exclude)s
          AND {COURSE_OVERLAP_SQL}
        ORDER BY c.course_date, c.start_time
        """,
        params,
    )
    courses = cur.fetchall()
    cur.execute(
        """
        SELECT b.id, b.booking_date, b.start_time, b.end_time, b.status, u.name AS user_name
        FROM bookings b
        JOIN users u ON u.id = b.user_id
        WHERE b.room_id = %(room_id)s
          AND b.status IN ('approved', 'borrowed')
          AND b.booking_date BETWEEN %(d_start)s AND %(d_end)s
          AND EXTRACT(DOW FROM b.booking_date) = %(dow)s
          AND b.start_time < %(e)s AND b.end_time > %(s)s
        ORDER BY b.booking_date, b.start_time
        """,
        params,
    )
    bookings = cur.fetchall()
    return {"courses": courses, "bookings": bookings}


def has_blockers(blockers: dict) -> bool:
    return bool(blockers["courses"] or blockers["bookings"])


def _hm(t: time) -> str:
    return t.strftime("%H:%M")


# ---------------------------------------------------------------------------
# 節次換算
# ---------------------------------------------------------------------------
def period_blocks(codes: List[str]) -> list:
    """勾選的節次 → 連續區段 [(start_time, end_time, "efg"), ...]；不連續的節次會拆成多段。"""
    idx = sorted({PERIOD_INDEX[c] for c in codes})
    blocks, run = [], []
    for i in idx:
        if run and i != run[-1] + 1:
            blocks.append(run); run = []
        run.append(i)
    if run:
        blocks.append(run)
    return [(PERIODS[r[0]][1], PERIODS[r[-1]][2], "".join(PERIODS[i][0] for i in r)) for r in blocks]


def period_range(start_t: time, end_t: time) -> Optional[tuple]:
    """時間剛好對齊節次時回傳 (第一節, 最後一節) 的索引，否則 None。"""
    s = next((i for i, p in enumerate(PERIODS) if p[1] == start_t), None)
    e = next((i for i, p in enumerate(PERIODS) if p[2] == end_t), None)
    return (s, e) if s is not None and e is not None and s <= e else None


def period_codes(start_t: time, end_t: time) -> str:
    """例如 13:30-16:20 → "efg"；時間沒有對齊節次時回傳空字串。"""
    r = period_range(start_t, end_t)
    return "".join(PERIODS[i][0] for i in range(r[0], r[1] + 1)) if r else ""


def time_text(start_t: time, end_t: time) -> str:
    """例如「efg（13:30-16:20）」；沒有對齊節次時只顯示時間。"""
    codes = period_codes(start_t, end_t)
    hm = f"{_hm(start_t)}-{_hm(end_t)}"
    return f"{codes}（{hm}）" if codes else hm


def snap_to_periods(start_t: time, end_t: time) -> tuple:
    """把任意時間換成最接近的節次：開始時間對齊最近的節次開始，結束時間對齊最近的節次結束。"""
    def minutes(t: time) -> int:
        return t.hour * 60 + t.minute
    s = min(range(len(PERIODS)), key=lambda i: (abs(minutes(PERIODS[i][1]) - minutes(start_t)), i))
    e = min(range(len(PERIODS)), key=lambda i: (abs(minutes(PERIODS[i][2]) - minutes(end_t)), i))
    e = max(e, s)
    return PERIODS[s][1], PERIODS[e][2]


def require_periods(start_t: time, end_t: time):
    if not period_range(start_t, end_t):
        raise HTTPException(400, "上課時間必須對齊節次（例如 a 08:10、e 13:30 開始）")


def describe_blockers(blockers: dict) -> str:
    parts = []
    for c in blockers["courses"]:
        when = f"每週，{c['course_date']}～{c['repeat_until']}" if c["repeat_until"] else str(c["course_date"])
        parts.append(f"課程「{c['course_name']}」（{c['teacher_name']}，{when} {_hm(c['start_time'])}-{_hm(c['end_time'])}）")
    for b in blockers["bookings"]:
        parts.append(f"借用 #{b['id']}（{b['user_name']}，{b['booking_date']} {_hm(b['start_time'])}-{_hm(b['end_time'])}）")
    return "、".join(parts)


# 兩門課 a、b 的時段重疊條件（自我 JOIN 用）
PAIR_OVERLAP_SQL = """
    a.course_date <= COALESCE(b.repeat_until, b.course_date)
    AND b.course_date <= COALESCE(a.repeat_until, a.course_date)
    AND EXTRACT(DOW FROM a.course_date) = EXTRACT(DOW FROM b.course_date)
    AND a.start_time < b.end_time AND b.start_time < a.end_time
"""

# 兩門課實際撞到的日期範圍（兩者星期幾相同，所以範圍內同星期幾的每一天都撞）
PAIR_RANGE_SQL = """
    GREATEST(a.course_date, b.course_date) AS overlap_start,
    LEAST(COALESCE(a.repeat_until, a.course_date), COALESCE(b.repeat_until, b.course_date)) AS overlap_end
"""


def compute_conflicts(cur) -> dict:
    """
    找出目前所有的排課衝突：
    - room：同一間「排定教室」、時段重疊的兩門已排定課程
    - teacher：同一位老師、時段重疊的兩門課程（不論是否已排定）
    - booking：已排定課程與模組二「已核准／借出中」的借用撞到同一教室、同一時段
    - unassignable：志願皆衝突、無法排定的課程
    每週重複的課程只要有任何一次撞到就算衝突，並附上撞到的日期範圍 overlap_start ~ overlap_end。
    """
    cur.execute(
        f"""
        SELECT a.id AS a_id, b.id AS b_id, r.room_code, r.name AS room_name, {PAIR_RANGE_SQL}
        FROM courses a
        JOIN courses b ON a.id < b.id
        JOIN rooms r ON r.id = a.assigned_room_id
        WHERE a.status = 'assigned' AND b.status = 'assigned'
          AND a.assigned_room_id = b.assigned_room_id
          AND {PAIR_OVERLAP_SQL}
        ORDER BY overlap_start, a.id, b.id
        """
    )
    room = cur.fetchall()
    cur.execute(
        f"""
        SELECT a.id AS a_id, b.id AS b_id, u.name AS teacher_name, {PAIR_RANGE_SQL}
        FROM courses a
        JOIN courses b ON a.id < b.id
        JOIN users u ON u.id = a.teacher_id
        WHERE a.teacher_id = b.teacher_id
          AND {PAIR_OVERLAP_SQL}
        ORDER BY overlap_start, a.id, b.id
        """
    )
    teacher = cur.fetchall()
    cur.execute(
        """
        SELECT c.id AS course_id, bk.id AS booking_id, bk.booking_date, bk.start_time, bk.end_time,
               bk.status AS booking_status, u.name AS user_name, r.room_code, r.name AS room_name
        FROM courses c
        JOIN bookings bk ON bk.room_id = c.assigned_room_id
        JOIN users u ON u.id = bk.user_id
        JOIN rooms r ON r.id = c.assigned_room_id
        WHERE c.status = 'assigned'
          AND bk.status IN ('approved', 'borrowed')
          AND bk.booking_date BETWEEN c.course_date AND COALESCE(c.repeat_until, c.course_date)
          AND EXTRACT(DOW FROM bk.booking_date) = EXTRACT(DOW FROM c.course_date)
          AND bk.start_time < c.end_time AND bk.end_time > c.start_time
        ORDER BY bk.booking_date, c.id
        """
    )
    booking = cur.fetchall()
    cur.execute("SELECT id FROM courses WHERE status = 'unassignable' ORDER BY created_at, id")
    unassignable = [r["id"] for r in cur.fetchall()]
    return {"room": room, "teacher": teacher, "booking": booking, "unassignable": unassignable}


def conflict_index(conflicts: dict) -> dict:
    """course_id -> [(起日, 迄日, 原因)]，讓日曆判斷「某一次上課」是否有衝突。"""
    idx = {}
    for p in conflicts["room"]:
        for cid in (p["a_id"], p["b_id"]):
            idx.setdefault(cid, []).append((p["overlap_start"], p["overlap_end"], f"教室 {p['room_code']} 重疊"))
    for p in conflicts["teacher"]:
        for cid in (p["a_id"], p["b_id"]):
            idx.setdefault(cid, []).append((p["overlap_start"], p["overlap_end"], "同一位老師時間重疊"))
    for b in conflicts["booking"]:
        idx.setdefault(b["course_id"], []).append(
            (b["booking_date"], b["booking_date"], f"與借用 #{b['booking_id']} 衝突"))
    return idx


def find_course_conflicts(room_id: int, date_: date, start_time: time, end_time: time,
                          exclude_course_id: Optional[int] = None, cur=None) -> list:
    """
    回傳在指定教室、指定日期與時段「已排定」的課程（含每週重複課程在該日的那一次）。

    用途：提供給模組二（預約借用）在申請／核准借用時，避開已排定的課程。
    例：
        from app.schedule import find_course_conflicts
        if find_course_conflicts(room_id, booking_date, start_time, end_time):
            raise HTTPException(409, "該時段已排定課程")
    呼叫的地方已經有 cursor 時傳入 cur，直接在同一個交易裡查詢，不另外開連線。
    """
    if cur is None:
        with get_conn() as conn, conn.cursor() as own:
            return find_course_conflicts(room_id, date_, start_time, end_time, exclude_course_id, own)
    slot = make_slot(date_, None, start_time, end_time)
    params = dict(slot, room_id=room_id, exclude=exclude_course_id or 0)
    cur.execute(
        f"""
        SELECT c.id, c.course_name, c.course_date, c.repeat_weekly, c.repeat_until,
               c.start_time, c.end_time, c.teacher_id, u.name AS teacher_name
        FROM courses c
        JOIN users u ON u.id = c.teacher_id
        WHERE c.status = 'assigned'
          AND c.assigned_room_id = %(room_id)s
          AND c.id <> %(exclude)s
          AND {COURSE_OVERLAP_SQL}
        ORDER BY c.start_time
        """,
        params,
    )
    return cur.fetchall()


# ---------------------------------------------------------------------------
# 資料模型與驗證
# ---------------------------------------------------------------------------
class CourseIn(BaseModel):
    course_name: str = ""
    course_date: Optional[date] = None
    start_time: Optional[time] = None
    end_time: Optional[time] = None
    repeat_weekly: bool = False
    repeat_until: Optional[date] = None
    preferences: List[Optional[int]] = []   # 依志願順序的 room_id，第一個為第一志願
    note: Optional[str] = None
    teacher_id: Optional[int] = None        # 只有管理員可指定；教師傳入會被忽略
    department: Optional[str] = None        # 開課系所（DEPARTMENTS 之一）
    periods: Optional[List[str]] = None     # 勾選的節次（例如 ["a", "b", "e"]）；有給時以節次為準
    max_students: Optional[int] = None      # 選課人數上限；None = 以教室容量為準（修改時沒送這個欄位 = 不變）


class LimitIn(BaseModel):
    max_students: Optional[int] = None      # None = 取消自訂上限，以教室容量為準


class CancelClassIn(BaseModel):
    reason: Optional[str] = None            # 停課原因（選填，學生看得到）


class MoveIn(BaseModel):
    day_delta: int = 0                      # 拖曳移動的天數（每週重複課程會整個系列一起移動）
    start_time: Optional[time] = None
    end_time: Optional[time] = None


class AssignIn(BaseModel):
    room_id: Optional[int] = None           # None = 取消排定，回到待排定
    force: bool = False                     # 教室在該時段已被佔用時，確認後仍強制指定


def clean_course(cur, data: CourseIn, user, existing=None) -> dict:
    name = (data.course_name or "").strip()
    if not name:
        raise HTTPException(400, "課程名稱不可空白")
    if len(name) > 100:
        raise HTTPException(400, "課程名稱不可超過 100 字")
    if not data.course_date:
        raise HTTPException(400, "請選擇日期")
    if data.periods is not None:
        codes = [str(c).strip().lower() for c in data.periods]
        if not codes:
            raise HTTPException(400, "請至少勾選一個節次")
        bad = [c for c in codes if c not in PERIOD_INDEX]
        if bad:
            raise HTTPException(400, f"不認得的節次：{'、'.join(bad)}")
        blocks = period_blocks(codes)
    else:
        if not data.start_time or not data.end_time:
            raise HTTPException(400, "請勾選上課節次")
        start_t = data.start_time.replace(second=0, microsecond=0, tzinfo=None)
        end_t = data.end_time.replace(second=0, microsecond=0, tzinfo=None)
        if end_t <= start_t:
            raise HTTPException(400, "結束時間要晚於開始時間")
        require_periods(start_t, end_t)
        blocks = [(start_t, end_t, period_codes(start_t, end_t))]
    start_t, end_t = blocks[0][0], blocks[0][1]

    repeat_until = None
    if data.repeat_weekly:
        if not data.repeat_until:
            raise HTTPException(400, "每週重複的課程請填寫重複結束日期")
        if data.repeat_until < data.course_date:
            raise HTTPException(400, "重複結束日期不可早於第一次上課日期")
        if data.repeat_until > data.course_date + timedelta(days=MAX_REPEAT_DAYS):
            raise HTTPException(400, "每週重複的期間最長一年")
        repeat_until = data.repeat_until

    # 志願：去掉空白欄位後依序排列
    prefs = [p for p in data.preferences if p is not None]
    if not prefs:
        raise HTTPException(400, "第一志願為必填")
    if len(prefs) > MAX_PREFERENCES:
        raise HTTPException(400, f"志願最多 {MAX_PREFERENCES} 個")
    if len(set(prefs)) != len(prefs):
        raise HTTPException(400, "同一門課的教室志願不可重複")
    cur.execute("SELECT id FROM rooms WHERE id = ANY(%s) AND bookable AND NOT hidden", (prefs,))
    if len(cur.fetchall()) != len(prefs):
        raise HTTPException(400, "志願中有不存在的教室")

    # 授課老師：一律以 session 為準，只有管理員可以指定
    if is_admin(user):
        teacher_id = data.teacher_id or (existing["teacher_id"] if existing else None)
        if not teacher_id:
            raise HTTPException(400, "請選擇授課老師")
        cur.execute("SELECT id FROM users WHERE id = %s AND role = 'teacher'", (teacher_id,))
        if not cur.fetchone():
            raise HTTPException(400, "找不到該授課老師（必須是身分為教師的使用者）")
    else:
        teacher_id = existing["teacher_id"] if existing else user["id"]
        cur.execute("SELECT id FROM users WHERE id = %s", (teacher_id,))
        if not cur.fetchone():
            raise HTTPException(400, "找不到目前登入的使用者，請重新登入")

    department = (data.department or "").strip()
    if not department:
        raise HTTPException(400, "請選擇開課系所")
    if department not in DEPARTMENT_COLLEGE:
        raise HTTPException(400, "開課系所不在系所清單中")

    if "max_students" in data.model_fields_set or not existing:
        max_students = clean_limit(data.max_students)
    else:
        max_students = existing["max_students"]

    note = (data.note or "").strip() or None
    return {
        "max_students": max_students,
        "blocks": blocks,           # 不連續的節次 → 多段，第一段存在這門課，其餘另外新增課程
        "department": department,
        "teacher_id": teacher_id,
        "course_name": name,
        "course_date": data.course_date,
        "start_time": start_t,
        "end_time": end_t,
        "repeat_weekly": bool(data.repeat_weekly),
        "repeat_until": repeat_until,
        "note": note,
        "preferences": prefs,
    }


def save_preferences(cur, course_id: int, prefs: list):
    cur.execute("DELETE FROM course_preferences WHERE course_id = %s", (course_id,))
    for rank, room_id in enumerate(prefs, start=1):
        cur.execute(
            "INSERT INTO course_preferences (course_id, rank, room_id) VALUES (%s, %s, %s)",
            (course_id, rank, room_id),
        )


def save_department(cur, course_id: int, department: str):
    cur.execute(
        """INSERT INTO course_departments (course_id, department) VALUES (%s, %s)
           ON CONFLICT (course_id) DO UPDATE SET department = EXCLUDED.department""",
        (course_id, department),
    )


def clean_limit(value: Optional[int]) -> Optional[int]:
    if value is not None and not 1 <= value <= MAX_SEAT_LIMIT:
        raise HTTPException(400, f"選課人數上限需介於 1～{MAX_SEAT_LIMIT}，留空則以教室容量為準")
    return value


def save_limit(cur, course_id: int, max_students: Optional[int]):
    """儲存選課人數上限；已選人數比新上限多時擋下（不會自動退選學生）。"""
    # 先鎖住這門課，和加選（enroll）依序處理，避免檢查完人數後又有人選進來
    cur.execute("SELECT id FROM courses WHERE id = %s FOR UPDATE", (course_id,))
    cur.execute("SELECT max_students FROM course_limits WHERE course_id = %s", (course_id,))
    old = cur.fetchone()
    if (old["max_students"] if old else None) == max_students:
        return
    if max_students is None:
        cur.execute("DELETE FROM course_limits WHERE course_id = %s", (course_id,))
        return
    cur.execute("SELECT COUNT(*) AS n FROM course_enrollments WHERE course_id = %s", (course_id,))
    count = cur.fetchone()["n"]
    if max_students < count:
        raise HTTPException(409, f"目前已有 {count} 人選課，上限不能低於 {count} 人")
    cur.execute(
        """INSERT INTO course_limits (course_id, max_students) VALUES (%s, %s)
           ON CONFLICT (course_id) DO UPDATE SET max_students = EXCLUDED.max_students""",
        (course_id, max_students),
    )


def load_cancellations(cur, course_ids: list, since: Optional[date] = None) -> dict:
    """course_id -> {停課日期: 原因}；給 since 就只取該日（含）之後的。"""
    if not course_ids:
        return {}
    cur.execute(
        """SELECT course_id, class_date, reason FROM course_cancellations
           WHERE course_id = ANY(%s) AND class_date >= %s ORDER BY class_date""",
        (list(course_ids), since or date.min),
    )
    out = {}
    for r in cur.fetchall():
        out.setdefault(r["course_id"], {})[r["class_date"]] = r["reason"] or ""
    return out


def shift_cancellations(cur, course_id: int, days: int):
    """整個系列移動幾天時，停課的那幾次也跟著移動。先刪再加，避免移動途中日期互相重複。"""
    if not days:
        return
    cur.execute("DELETE FROM course_cancellations WHERE course_id = %s RETURNING class_date, reason, cancelled_by",
                (course_id,))
    for r in cur.fetchall():
        cur.execute(
            "INSERT INTO course_cancellations (course_id, class_date, reason, cancelled_by) VALUES (%s, %s, %s, %s)",
            (course_id, r["class_date"] + timedelta(days=days), r["reason"], r["cancelled_by"]),
        )


def prune_cancellations(cur, course_id: int):
    """修改上課日期後，清掉已經不是上課日的停課紀錄。"""
    cur.execute(
        """DELETE FROM course_cancellations x USING courses c
           WHERE c.id = x.course_id AND c.id = %s
             AND NOT (x.class_date BETWEEN c.course_date AND COALESCE(c.repeat_until, c.course_date)
                      AND (x.class_date - c.course_date) %% 7 = 0)""",
        (course_id,),
    )


def with_college(row: dict) -> dict:
    """依 department 補上 college（未設定系所時兩者皆為 None）。"""
    row["college"] = DEPARTMENT_COLLEGE.get(row.get("department"))
    return row


# ---------------------------------------------------------------------------
# 查詢共用
# ---------------------------------------------------------------------------
COURSE_SELECT = """
SELECT c.*, u.name AS teacher_name,
       ar.room_code AS assigned_room_code, ar.name AS assigned_room_name,
       ar.capacity AS assigned_room_capacity,
       (SELECT COUNT(*) FROM course_enrollments ce WHERE ce.course_id = c.id)::int AS enrolled_count,
       (SELECT cd.department FROM course_departments cd WHERE cd.course_id = c.id) AS department,
       cl.max_students, LEAST(cl.max_students, ar.capacity) AS seat_limit,
       COALESCE((
           SELECT json_agg(json_build_object('rank', p.rank, 'room_id', p.room_id,
                                             'room_code', r.room_code, 'room_name', r.name)
                           ORDER BY p.rank)
           FROM course_preferences p
           JOIN rooms r ON r.id = p.room_id
           WHERE p.course_id = c.id
       ), '[]'::json) AS preferences
FROM courses c
JOIN users u ON u.id = c.teacher_id
LEFT JOIN rooms ar ON ar.id = c.assigned_room_id
LEFT JOIN course_limits cl ON cl.course_id = c.id
"""


def fetch_course(cur, course_id: int):
    cur.execute(COURSE_SELECT + " WHERE c.id = %s", (course_id,))
    row = cur.fetchone()
    if not row:
        raise HTTPException(404, "找不到該課程")
    return row


def can_edit(user, course) -> bool:
    if is_admin(user):
        return True
    return user.get("role") == "teacher" and course["teacher_id"] == user.get("id")


def present(user, course) -> dict:
    """加上 can_edit 旗標；非本人或管理員看不到備註。"""
    row = with_college(dict(course))
    row["can_edit"] = can_edit(user, course)
    if not row["can_edit"]:
        row["note"] = None
    return row


# ---------------------------------------------------------------------------
# 頁面（未登入時頁面會顯示「請先登入」）
# ---------------------------------------------------------------------------
@router.get("/schedule", response_class=HTMLResponse)
def schedule_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="schedule.html",
        context={"user": request.session.get("user")},
    )


# ---------------------------------------------------------------------------
# 基本資料 API
# ---------------------------------------------------------------------------
@router.get("/api/schedule/rooms")
def schedule_rooms(request: Request):
    require_login(request)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, room_code, name FROM rooms WHERE bookable AND NOT hidden ORDER BY room_code")
        return cur.fetchall()


@router.get("/api/schedule/departments")
def schedule_departments(request: Request):
    require_login(request)
    return [{"college": college, "departments": depts} for college, depts in DEPARTMENTS]


@router.get("/api/schedule/teachers")
def schedule_teachers(request: Request):
    require_login(request)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, name FROM users WHERE role = 'teacher' ORDER BY name")
        return cur.fetchall()


# ---------------------------------------------------------------------------
# 課程 CRUD API
# ---------------------------------------------------------------------------
def select_courses(cur, teacher_id: Optional[int] = None, room_id: Optional[int] = None,
                   start: Optional[date] = None, end: Optional[date] = None) -> list:
    """依條件查詢課程；start / end 為日期區間（含），每週重複課程只要期間有交集就會列出。"""
    where, params = [], []
    if teacher_id:
        where.append("c.teacher_id = %s"); params.append(teacher_id)
    if room_id:
        # 已排定看排定教室；尚未排定看第一志願
        where.append(
            """(c.assigned_room_id = %s OR (c.assigned_room_id IS NULL AND EXISTS (
                   SELECT 1 FROM course_preferences p
                   WHERE p.course_id = c.id AND p.rank = 1 AND p.room_id = %s)))"""
        )
        params += [room_id, room_id]
    if start:
        where.append("COALESCE(c.repeat_until, c.course_date) >= %s"); params.append(start)
    if end:
        where.append("c.course_date <= %s"); params.append(end)
    sql = COURSE_SELECT + (" WHERE " + " AND ".join(where) if where else "") + \
        " ORDER BY c.course_date, c.start_time, c.id"
    cur.execute(sql, params)
    return cur.fetchall()


@router.get("/api/schedule/courses")
def list_courses(
    request: Request,
    mine: bool = False,
    teacher_id: Optional[int] = None,
    room_id: Optional[int] = None,
    start: Optional[date] = None,
    end: Optional[date] = None,
):
    user = require_login(request)
    if mine:
        teacher_id = user["id"]
    with get_conn() as conn, conn.cursor() as cur:
        rows = select_courses(cur, teacher_id=teacher_id, room_id=room_id, start=start, end=end)
        return [present(user, c) for c in rows]


def occurrences(course, start: date, end: date) -> list:
    """課程在 [start, end) 區間內的每一次上課日期。"""
    first, last = course["course_date"], course["repeat_until"] or course["course_date"]
    d = first
    if d < start:
        d += timedelta(days=7 * -(-(start - d).days // 7))   # 跳到 start 當天或之後的第一次
    result = []
    while d <= last and d < end:
        result.append(d)
        d += timedelta(days=7)
    return result


@router.get("/api/schedule/events")
def calendar_events(
    request: Request,
    start: date,
    end: date,
    room_id: Optional[int] = None,
    teacher_id: Optional[int] = None,
):
    """週日曆用：把課程（含每週重複）展開成 [start, end) 期間內的每一次上課。"""
    user = require_login(request)
    if end <= start or (end - start).days > 62:
        raise HTTPException(400, "查詢的日期範圍不正確")
    with get_conn() as conn, conn.cursor() as cur:
        rows = select_courses(cur, teacher_id=teacher_id, room_id=room_id,
                              start=start, end=end - timedelta(days=1))
        conflicts = conflict_index(compute_conflicts(cur))
        cancelled = load_cancellations(cur, [c["id"] for c in rows], since=start)
    events = []
    for c in rows:
        course = present(user, c)
        first_pref = c["preferences"][0] if c["preferences"] else None
        for d in occurrences(c, start, end):
            reasons = sorted({why for s, e, why in conflicts.get(c["id"], []) if s <= d <= e})
            off = cancelled.get(c["id"], {}).get(d)
            events.append({
                "cancelled": off is not None,
                "cancel_reason": off or None,
                "conflict": bool(reasons),
                "conflict_reasons": reasons,
                "id": f"{c['id']}_{d.isoformat()}",
                "course_id": c["id"],
                "date": d,
                "start": f"{d.isoformat()}T{_hm(c['start_time'])}",
                "end": f"{d.isoformat()}T{_hm(c['end_time'])}",
                "course": course,
                "first_pref_code": first_pref["room_code"] if first_pref else None,
            })
    return events


@router.get("/api/schedule/courses/{course_id}")
def get_course(course_id: int, request: Request):
    user = require_login(request)
    with get_conn() as conn, conn.cursor() as cur:
        return present(user, fetch_course(cur, course_id))


def insert_course(cur, d: dict, start_t: time, end_t: time) -> int:
    """新增一門課（含志願與開課系所），回傳新課程 id。"""
    cur.execute(
        """INSERT INTO courses (teacher_id, course_name, course_date, start_time, end_time,
                                repeat_weekly, repeat_until, note)
           VALUES (%(teacher_id)s, %(course_name)s, %(course_date)s, %(start_time)s, %(end_time)s,
                   %(repeat_weekly)s, %(repeat_until)s, %(note)s)
           RETURNING id""",
        dict(d, start_time=start_t, end_time=end_t),
    )
    course_id = cur.fetchone()["id"]
    save_preferences(cur, course_id, d["preferences"])
    save_department(cur, course_id, d["department"])
    save_limit(cur, course_id, d["max_students"])
    return course_id


def split_info(d: dict, ids: list) -> dict:
    """不連續節次拆成多門課時，回傳給前端顯示的說明。"""
    if len(ids) <= 1:
        return {"split_ids": ids, "split_message": None}
    parts = "、".join(code for _, _, code in d["blocks"])
    return {"split_ids": ids,
            "split_message": f"勾選的節次不連續，已拆成 {len(ids)} 門課登記（{parts}），之後各自排教室與選課"}


@router.post("/api/schedule/courses")
def create_course(data: CourseIn, request: Request):
    user = require_editor(request)
    with get_conn() as conn, conn.cursor() as cur:
        d = clean_course(cur, data, user)
        ids = [insert_course(cur, d, s, e) for s, e, _ in d["blocks"]]
        result = present(user, fetch_course(cur, ids[0]))
        result.update(split_info(d, ids))
        return result


@router.put("/api/schedule/courses/{course_id}")
def update_course(course_id: int, data: CourseIn, request: Request):
    user = require_editor(request)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (ASSIGN_LOCK_KEY,))
        old = fetch_course(cur, course_id)
        if not can_edit(user, old):
            raise HTTPException(403, "只能修改自己的課程")
        d = clean_course(cur, data, user, existing=old)

        old_prefs = [p["room_id"] for p in old["preferences"]]
        time_changed = (
            d["course_date"] != old["course_date"]
            or d["start_time"] != old["start_time"]
            or d["end_time"] != old["end_time"]
            or d["repeat_until"] != old["repeat_until"]
        )
        reset = time_changed or d["preferences"] != old_prefs

        d["id"] = course_id
        cur.execute(
            """UPDATE courses SET teacher_id = %(teacher_id)s, course_name = %(course_name)s,
                   course_date = %(course_date)s, start_time = %(start_time)s, end_time = %(end_time)s,
                   repeat_weekly = %(repeat_weekly)s, repeat_until = %(repeat_until)s,
                   note = %(note)s, updated_at = now()
               WHERE id = %(id)s""",
            d,
        )
        if reset:
            # 日期、時間或志願有變更 → 排定結果清空，回到待排定
            cur.execute(
                """UPDATE courses SET status = 'pending', assigned_room_id = NULL, assigned_rank = NULL
                   WHERE id = %s""",
                (course_id,),
            )
        prune_cancellations(cur, course_id)
        save_preferences(cur, course_id, d["preferences"])
        save_department(cur, course_id, d["department"])
        save_limit(cur, course_id, d["max_students"])
        # 不連續的節次：第一段留在這門課，其餘段另外新增同名課程
        ids = [course_id] + [insert_course(cur, d, s, e) for s, e, _ in d["blocks"][1:]]
        result = present(user, fetch_course(cur, course_id))
        result.update(split_info(d, ids))
        result["reset"] = reset and old["status"] != "pending"
        return result


@router.put("/api/schedule/courses/{course_id}/limit")
def set_course_limit(course_id: int, data: LimitIn, request: Request):
    """單獨修改選課人數上限：不影響時間、志願與排定結果。"""
    user = require_editor(request)
    limit = clean_limit(data.max_students)
    with get_conn() as conn, conn.cursor() as cur:
        if not can_edit(user, fetch_course(cur, course_id)):
            raise HTTPException(403, "只能修改自己的課程")
        save_limit(cur, course_id, limit)
        return present(user, fetch_course(cur, course_id))


def editable_class(cur, user, course_id: int, class_date: date) -> dict:
    """停課／恢復前的共同檢查：是自己的課、那天真的有上課、而且還沒過。"""
    course = fetch_course(cur, course_id)
    if not can_edit(user, course):
        raise HTTPException(403, "只能調整自己的課程")
    if not occurrences(course, class_date, class_date + timedelta(days=1)):
        raise HTTPException(400, f"「{course['course_name']}」在 {class_date} 沒有上課，請重新整理")
    if class_date < date.today():
        raise HTTPException(400, "這次上課的日期已經過了，不能再調整")
    return course


@router.put("/api/schedule/courses/{course_id}/cancellations/{class_date}")
def cancel_class(course_id: int, class_date: date, data: CancelClassIn, request: Request):
    """單次停課：只影響這一次，其他週照常；教室仍保留。已停課時再送出 = 修改原因。"""
    user = require_editor(request)
    reason = (data.reason or "").strip() or None
    if reason and len(reason) > 200:
        raise HTTPException(400, "停課原因不可超過 200 字")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM courses WHERE id = %s FOR UPDATE", (course_id,))   # 避免同時有人改上課日期
        editable_class(cur, user, course_id, class_date)
        cur.execute(
            """INSERT INTO course_cancellations (course_id, class_date, reason, cancelled_by) VALUES (%s, %s, %s, %s)
               ON CONFLICT (course_id, class_date) DO UPDATE
               SET reason = EXCLUDED.reason, cancelled_by = EXCLUDED.cancelled_by, created_at = now()""",
            (course_id, class_date, reason, user["id"]),
        )
    return {"course_id": course_id, "class_date": class_date, "cancelled": True, "reason": reason}


@router.delete("/api/schedule/courses/{course_id}/cancellations/{class_date}")
def restore_class(course_id: int, class_date: date, request: Request):
    """恢復上課。"""
    user = require_editor(request)
    with get_conn() as conn, conn.cursor() as cur:
        editable_class(cur, user, course_id, class_date)
        cur.execute("DELETE FROM course_cancellations WHERE course_id = %s AND class_date = %s", (course_id, class_date))
    return {"course_id": course_id, "class_date": class_date, "cancelled": False}


@router.delete("/api/schedule/courses/{course_id}")
def delete_course(course_id: int, request: Request):
    user = require_editor(request)
    with get_conn() as conn, conn.cursor() as cur:
        course = fetch_course(cur, course_id)
        if not can_edit(user, course):
            raise HTTPException(403, "只能刪除自己的課程")
        cur.execute("DELETE FROM courses WHERE id = %s", (course_id,))
        return {"deleted": course_id}


# ---------------------------------------------------------------------------
# 管理員：依志願自動排定
# ---------------------------------------------------------------------------
@router.post("/api/schedule/auto-assign")
def auto_assign(request: Request):
    """
    依建立時間先後處理「待排定」與「無法排定」的課程（無法排定的會重新嘗試，
    因為其他課程可能已改時間或刪除），依序嘗試第 1、2、3… 志願，
    選第一間在該時段沒有被已排定課程、也沒有被模組二已核准／借出中借用佔用的教室；
    全部志願都衝突則標記為 unassignable。
    在同一個交易內完成，前面排定的課程會影響後面課程的判斷。
    """
    require_admin(request)
    assigned, unassignable = [], []
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (ASSIGN_LOCK_KEY,))
        cur.execute(
            COURSE_SELECT + " WHERE c.status IN ('pending', 'unassignable') ORDER BY c.created_at, c.id"
        )
        for course in cur.fetchall():
            slot = slot_of(course)
            chosen = None
            reasons = []
            for pref in course["preferences"]:
                blockers = room_blockers(cur, pref["room_id"], slot, exclude_course_id=course["id"])
                if not has_blockers(blockers):
                    chosen = pref
                    break
                reasons.append(f"第 {pref['rank']} 志願 {pref['room_code']} 被 {describe_blockers(blockers)} 佔用")

            if chosen:
                cur.execute(
                    """UPDATE courses SET status = 'assigned', assigned_room_id = %s, assigned_rank = %s,
                           updated_at = now() WHERE id = %s""",
                    (chosen["room_id"], chosen["rank"], course["id"]),
                )
                assigned.append({
                    "id": course["id"], "course_name": course["course_name"],
                    "teacher_name": course["teacher_name"],
                    "room_code": chosen["room_code"], "rank": chosen["rank"],
                })
            else:
                cur.execute(
                    """UPDATE courses SET status = 'unassignable', assigned_room_id = NULL, assigned_rank = NULL,
                           updated_at = now() WHERE id = %s""",
                    (course["id"],),
                )
                unassignable.append({
                    "id": course["id"], "course_name": course["course_name"],
                    "teacher_name": course["teacher_name"],
                    "reasons": reasons or ["沒有任何教室志願"],
                })
    return {"assigned": assigned, "unassignable": unassignable}


# ---------------------------------------------------------------------------
# 管理員：時間衝突課程清單
# ---------------------------------------------------------------------------
WEEKDAY_TEXT = "日一二三四五六"


def _overlap_text(a, b, d_start: date, d_end: date) -> str:
    """描述兩門課撞到的日期與時段，例如「2026-12-16～2026-12-30 每週三 10:00-11:00」。"""
    s = max(a["start_time"], b["start_time"])
    e = min(a["end_time"], b["end_time"])
    if d_start == d_end:
        when = f"{d_start}（{WEEKDAY_TEXT[d_start.isoweekday() % 7]}）"
    else:
        when = f"{d_start}～{d_end} 每週{WEEKDAY_TEXT[d_start.isoweekday() % 7]}"
    return f"{when} {_hm(s)}-{_hm(e)}"


@router.get("/api/schedule/conflicts")
def list_conflicts(request: Request):
    user = require_admin(request)
    with get_conn() as conn, conn.cursor() as cur:
        conflicts = compute_conflicts(cur)
        ids = {p["a_id"] for p in conflicts["room"] + conflicts["teacher"]} | \
              {p["b_id"] for p in conflicts["room"] + conflicts["teacher"]} | \
              {b["course_id"] for b in conflicts["booking"]} | set(conflicts["unassignable"])
        courses = {}
        if ids:
            cur.execute(COURSE_SELECT + " WHERE c.id = ANY(%s)", (list(ids),))
            courses = {c["id"]: c for c in cur.fetchall()}

    def pair(p, reason):
        a, b = courses[p["a_id"]], courses[p["b_id"]]
        return {
            "courses": [present(user, a), present(user, b)],
            "overlap_start": p["overlap_start"],
            "overlap_end": p["overlap_end"],
            "reason": f"{reason}：{_overlap_text(a, b, p['overlap_start'], p['overlap_end'])} 時段重疊",
        }

    room = [pair(p, f"同一間排定教室 {p['room_code']}") for p in conflicts["room"]]
    teacher = [pair(p, f"同一位老師 {p['teacher_name']}") for p in conflicts["teacher"]]
    booking = []
    for b in conflicts["booking"]:
        c = courses[b["course_id"]]
        booking.append({
            "course": present(user, c),
            "booking": {"id": b["booking_id"], "booking_date": b["booking_date"],
                        "start_time": b["start_time"], "end_time": b["end_time"],
                        "status": b["booking_status"], "user_name": b["user_name"]},
            "overlap_start": b["booking_date"],
            "reason": (f"排定教室 {b['room_code']} 與借用 #{b['booking_id']}（{b['user_name']}，"
                       f"{'已核准' if b['booking_status'] == 'approved' else '借出中'}）"
                       f"在 {b['booking_date']} {_hm(max(c['start_time'], b['start_time']))}-"
                       f"{_hm(min(c['end_time'], b['end_time']))} 重疊"),
        })
    unassignable = [
        {"course": present(user, courses[cid]), "overlap_start": courses[cid]["course_date"],
         "reason": "所有教室志願在該時段皆已被佔用，無法排定"}
        for cid in conflicts["unassignable"]
    ]
    return {"room": room, "teacher": teacher, "booking": booking, "unassignable": unassignable}


# ---------------------------------------------------------------------------
# 管理員：在週日曆拖曳課程（修改日期與時間）
# ---------------------------------------------------------------------------
@router.patch("/api/schedule/courses/{course_id}/time")
def move_course(course_id: int, data: MoveIn, request: Request):
    """
    拖曳後立即存檔。改時間後重新檢查原排定教室在新時段是否仍可用：
    - 仍可用：保留排定
    - 不可用：清空排定、改回待排定，回傳 room_released = true 與原因
    - 原本「無法排定」的課程：改回待排定，等待重新排定
    """
    user = require_admin(request)
    if not data.start_time or not data.end_time:
        raise HTTPException(400, "請提供開始與結束時間")
    start_t = data.start_time.replace(second=0, microsecond=0, tzinfo=None)
    end_t = data.end_time.replace(second=0, microsecond=0, tzinfo=None)
    if end_t <= start_t:
        raise HTTPException(400, "結束時間要晚於開始時間")
    require_periods(start_t, end_t)
    if abs(data.day_delta) > MAX_REPEAT_DAYS:
        raise HTTPException(400, "移動的天數過大")

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (ASSIGN_LOCK_KEY,))
        course = fetch_course(cur, course_id)
        delta = timedelta(days=data.day_delta)
        new_date = course["course_date"] + delta
        new_until = course["repeat_until"] + delta if course["repeat_until"] else None

        status, room_id, rank = course["status"], course["assigned_room_id"], course["assigned_rank"]
        room_released, message = False, None
        if status == "assigned":
            blockers = room_blockers(cur, room_id, make_slot(new_date, new_until, start_t, end_t),
                                     exclude_course_id=course_id)
            if has_blockers(blockers):
                room_released = True
                message = (f"原排定教室 {course['assigned_room_code']} 在新時段已被佔用"
                           f"（{describe_blockers(blockers)}），已改回待排定")
                status, room_id, rank = "pending", None, None
        elif status == "unassignable":
            status = "pending"

        cur.execute(
            """UPDATE courses SET course_date = %s, repeat_until = %s, start_time = %s, end_time = %s,
                   status = %s, assigned_room_id = %s, assigned_rank = %s, updated_at = now()
               WHERE id = %s""",
            (new_date, new_until, start_t, end_t, status, room_id, rank, course_id),
        )
        shift_cancellations(cur, course_id, data.day_delta)
        result = present(user, fetch_course(cur, course_id))
        result["room_released"] = room_released
        result["message"] = message
        return result


# ---------------------------------------------------------------------------
# 管理員：手動指定排定教室
# ---------------------------------------------------------------------------
@router.put("/api/schedule/courses/{course_id}/assign")
def assign_room(course_id: int, data: AssignIn, request: Request):
    user = require_admin(request)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (ASSIGN_LOCK_KEY,))
        course = fetch_course(cur, course_id)

        if data.room_id is None:
            cur.execute(
                """UPDATE courses SET status = 'pending', assigned_room_id = NULL, assigned_rank = NULL,
                       updated_at = now() WHERE id = %s""",
                (course_id,),
            )
            return present(user, fetch_course(cur, course_id))

        cur.execute("SELECT id FROM rooms WHERE id = %s", (data.room_id,))
        if not cur.fetchone():
            raise HTTPException(400, "找不到該教室")

        blockers = room_blockers(cur, data.room_id, slot_of(course), exclude_course_id=course_id)
        if has_blockers(blockers) and not data.force:
            raise HTTPException(409, f"該教室在此時段已被佔用：{describe_blockers(blockers)}")

        rank = next((p["rank"] for p in course["preferences"] if p["room_id"] == data.room_id), None)
        cur.execute(
            """UPDATE courses SET status = 'assigned', assigned_room_id = %s, assigned_rank = %s,
                   updated_at = now() WHERE id = %s""",
            (data.room_id, rank, course_id),
        )
        return present(user, fetch_course(cur, course_id))


# ---------------------------------------------------------------------------
# 學生選課
#
# - 只有已排定教室（status = 'assigned'）且尚未結束的課程可以加選
# - 人數上限 = 老師設定的上限（course_limits）與排定教室容量（rooms.capacity）取較小者；都沒有 = 不限
# - 課程之後被改時間、換教室或改回待排定時不會自動退選，
#   而是比對加選當下的快照（snap_*）標示「此課程已異動」「教室待排定」「時間衝突」
# ---------------------------------------------------------------------------
class EnrollIn(BaseModel):
    course_id: Optional[int] = None


# 學生看得到的課程欄位（不含備註與志願），e.* 為目前登入學生自己的選課紀錄（未選則為 NULL）
STUDENT_COURSE_SELECT = """
SELECT c.id, c.teacher_id, c.course_name, c.course_date, c.start_time, c.end_time,
       c.repeat_weekly, c.repeat_until, c.status, c.assigned_room_id,
       u.name AS teacher_name, cd.department,
       ar.room_code AS assigned_room_code, ar.name AS assigned_room_name, ar.capacity AS room_capacity,
       LEAST(cl.max_students, ar.capacity) AS seat_limit,
       (SELECT COUNT(*) FROM course_enrollments x WHERE x.course_id = c.id)::int AS enrolled_count,
       e.id AS enrollment_id, e.created_at AS enrolled_at,
       e.snap_course_date, e.snap_repeat_until, e.snap_start_time, e.snap_end_time, e.snap_room_id,
       sr.room_code AS snap_room_code
FROM courses c
JOIN users u ON u.id = c.teacher_id
LEFT JOIN rooms ar ON ar.id = c.assigned_room_id
LEFT JOIN course_departments cd ON cd.course_id = c.id
LEFT JOIN course_limits cl ON cl.course_id = c.id
LEFT JOIN course_enrollments e ON e.course_id = c.id AND e.student_id = %(sid)s
LEFT JOIN rooms sr ON sr.id = e.snap_room_id
"""

STUDENT_COURSE_KEYS = (
    "id", "teacher_id", "course_name", "course_date", "start_time", "end_time",
    "repeat_weekly", "repeat_until", "status", "assigned_room_id", "teacher_name",
    "assigned_room_code", "assigned_room_name", "room_capacity", "seat_limit", "enrolled_count", "department",
)


def last_date(course) -> date:
    return course["repeat_until"] or course["course_date"]


def when_text(course_date: date, repeat_until: Optional[date], start_time: time, end_time: time) -> str:
    """例如「每週三 2026-09-09～2027-01-13 cd（10:10-12:00）」或「2026-09-09（三） cd（10:10-12:00）」。"""
    wd = WEEKDAY_TEXT[course_date.isoweekday() % 7]
    if repeat_until:
        return f"每週{wd} {course_date}～{repeat_until} {time_text(start_time, end_time)}"
    return f"{course_date}（{wd}） {time_text(start_time, end_time)}"


def course_when(course) -> str:
    return when_text(course["course_date"], course["repeat_until"], course["start_time"], course["end_time"])


def slot_overlap(a, b):
    """兩門課（含每週重複）實際撞到的日期範圍 (起, 迄)；沒撞到回傳 None。判斷規則同 PAIR_OVERLAP_SQL。"""
    sa, sb = slot_of(a), slot_of(b)
    if sa["dow"] != sb["dow"] or not (sa["s"] < sb["e"] and sb["s"] < sa["e"]):
        return None
    start, end = max(sa["d_start"], sb["d_start"]), min(sa["d_end"], sb["d_end"])
    return (start, end) if start <= end else None


def conflict_message(course, other, start: date, end: date) -> str:
    return (f"與已選課程「{other['course_name']}」（{course_when(other)}）時間衝突，"
            f"重疊時段：{_overlap_text(course, other, start, end)}")


def student_course(row, my_courses: list, today: date) -> dict:
    """整理成學生看到的課程資料，並加上選課狀態與異動標示。my_courses = 自己已選的所有課程。"""
    r = with_college({k: row[k] for k in STUDENT_COURSE_KEYS})
    cap, count = row["seat_limit"], row["enrolled_count"]
    enrolled = row["enrollment_id"] is not None
    r["is_enrolled"] = enrolled
    r["enrolled_at"] = row["enrolled_at"]
    r["is_open"] = row["status"] == "assigned" and last_date(row) >= today
    r["is_full"] = cap is not None and count >= cap
    r["over_capacity"] = cap is not None and count > cap

    conflicts = []
    for other in my_courses:
        if other["id"] == row["id"]:
            continue
        ov = slot_overlap(row, other)
        if ov:
            conflicts.append({
                "course_id": other["id"], "course_name": other["course_name"],
                "overlap_start": ov[0], "overlap_end": ov[1],
                "message": conflict_message(row, other, ov[0], ov[1]),
            })
    r["conflicts"] = conflicts

    alerts = []
    if enrolled:
        snap_when = when_text(row["snap_course_date"], row["snap_repeat_until"],
                              row["snap_start_time"], row["snap_end_time"])
        r["time_changed"] = snap_when != course_when(row)
        r["room_pending"] = row["status"] != "assigned"
        r["room_changed"] = not r["room_pending"] and row["snap_room_id"] != row["assigned_room_id"]
        if r["time_changed"]:
            alerts.append(f"此課程已異動：上課時間由「{snap_when}」改為「{course_when(row)}」")
        if r["room_changed"]:
            old = row["snap_room_code"] or "（待排定）"
            alerts.append(f"此課程已異動：教室由 {old} 改為 {row['assigned_room_code']}")
        if r["room_pending"]:
            alerts.append("教室待排定：此課程目前沒有排定教室")
        alerts += [f"時間衝突：{c['message']}" for c in conflicts]
        r["changed"] = r["time_changed"] or r["room_changed"]
        r["can_enroll"], r["block_reason"] = False, "已選"
    else:
        r["time_changed"] = r["room_changed"] = r["room_pending"] = r["changed"] = False
        if not r["is_open"]:
            reason = "課程已結束" if row["status"] == "assigned" else "教室待排定，暫不開放選課"
        elif r["is_full"]:
            reason = "已額滿"
        elif conflicts:
            reason = "與已選課程時間衝突"
        else:
            reason = None
        r["can_enroll"], r["block_reason"] = reason is None, reason
    r["alerts"] = alerts
    return r


def fetch_student_courses(cur, sid: int, where: str, params: Optional[dict] = None) -> list:
    cur.execute(STUDENT_COURSE_SELECT + " WHERE " + where + " ORDER BY c.course_date, c.start_time, c.id",
                dict(params or {}, sid=sid))
    return cur.fetchall()


def my_enrolled_rows(cur, sid: int) -> list:
    return fetch_student_courses(cur, sid, "e.id IS NOT NULL")


@router.get("/api/schedule/enroll/courses")
def enroll_course_list(request: Request):
    """選課分頁：可加選的課程（已排定且尚未結束），以及自己已選的所有課程（含已異動／待排定）。"""
    user = require_student(request)
    today = date.today()
    with get_conn() as conn, conn.cursor() as cur:
        mine = my_enrolled_rows(cur, user["id"])
        rows = fetch_student_courses(
            cur, user["id"],
            "((c.status = 'assigned' AND COALESCE(c.repeat_until, c.course_date) >= %(today)s) OR e.id IS NOT NULL)",
            {"today": today},
        )
    return [student_course(r, mine, today) for r in rows]


@router.get("/api/schedule/enrollments/mine")
def my_enrollments(request: Request):
    user = require_student(request)
    today = date.today()
    with get_conn() as conn, conn.cursor() as cur:
        mine = my_enrolled_rows(cur, user["id"])
        cancelled = load_cancellations(cur, [r["id"] for r in mine], since=today)
    # cancellations：今天以後的停課，讓學生在「我的課表」上方一次看到
    return [dict(student_course(r, mine, today),
                 cancellations=[{"date": d, "reason": why or None} for d, why in cancelled.get(r["id"], {}).items()])
            for r in mine]


@router.post("/api/schedule/enrollments")
def enroll(data: EnrollIn, request: Request):
    user = require_student(request)
    sid = user["id"]
    if not data.course_id:
        raise HTTPException(400, "請指定要加選的課程")
    today = date.today()
    with get_conn() as conn, conn.cursor() as cur:
        # 同一位學生的加選依序處理（避免同時加選兩門互相衝突的課）
        cur.execute("SELECT pg_advisory_xact_lock(%s, %s)", (ENROLL_LOCK_KEY, sid))
        cur.execute("SELECT id FROM users WHERE id = %s", (sid,))
        if not cur.fetchone():
            raise HTTPException(400, "找不到目前登入的使用者，請重新登入")

        # 鎖住這門課：多人同時搶最後一個名額時，後到的人會等前一筆完成後再計算人數
        cur.execute(
            """SELECT c.*, r.room_code AS assigned_room_code, r.capacity AS room_capacity
               FROM courses c LEFT JOIN rooms r ON r.id = c.assigned_room_id
               WHERE c.id = %s FOR UPDATE OF c""",
            (data.course_id,),
        )
        course = cur.fetchone()
        if not course:
            raise HTTPException(404, "找不到該課程")
        if course["status"] != "assigned" or not course["assigned_room_id"]:
            raise HTTPException(400, f"課程「{course['course_name']}」尚未排定教室，暫不開放選課")
        if last_date(course) < today:
            raise HTTPException(400, f"課程「{course['course_name']}」已結束，無法加選")

        cur.execute("SELECT 1 FROM course_enrollments WHERE course_id = %s AND student_id = %s",
                    (course["id"], sid))
        if cur.fetchone():
            raise HTTPException(409, f"你已經選過「{course['course_name']}」")

        # 與自己已選課程的時間衝突（含每週重複）
        cur.execute(
            f"""SELECT c.id, c.course_name, c.course_date, c.repeat_until, c.start_time, c.end_time
                FROM course_enrollments e
                JOIN courses c ON c.id = e.course_id
                WHERE e.student_id = %(sid)s AND {COURSE_OVERLAP_SQL}
                ORDER BY c.course_date, c.start_time""",
            dict(slot_of(course), sid=sid),
        )
        clashes = cur.fetchall()
        if clashes:
            msgs = []
            for other in clashes:
                s, e = max(course["course_date"], other["course_date"]), min(last_date(course), last_date(other))
                msgs.append(conflict_message(course, other, s, e))
            raise HTTPException(409, f"無法加選「{course['course_name']}」：" + "；".join(msgs))

        cur.execute("SELECT COUNT(*) AS n FROM course_enrollments WHERE course_id = %s", (course["id"],))
        count = cur.fetchone()["n"]
        # 取得課程鎖之後才讀上限，才會拿到老師剛改好的值
        cur.execute("SELECT max_students FROM course_limits WHERE course_id = %s", (course["id"],))
        limit = cur.fetchone()
        caps = [x for x in (limit["max_students"] if limit else None, course["room_capacity"]) if x is not None]
        cap = min(caps) if caps else None
        if cap is not None and count >= cap:
            raise HTTPException(409, f"「{course['course_name']}」已額滿（{count} / {cap} 人）")

        try:
            cur.execute(
                """INSERT INTO course_enrollments (course_id, student_id, snap_course_date, snap_repeat_until,
                                                   snap_start_time, snap_end_time, snap_room_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (course["id"], sid, course["course_date"], course["repeat_until"],
                 course["start_time"], course["end_time"], course["assigned_room_id"]),
            )
        except psycopg2.errors.UniqueViolation:
            raise HTTPException(409, f"你已經選過「{course['course_name']}」")
        return {"enrolled": course["id"], "course_name": course["course_name"],
                "enrolled_count": count + 1, "seat_limit": cap}


@router.delete("/api/schedule/enrollments/{course_id}")
def drop_course(course_id: int, request: Request):
    user = require_student(request)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """DELETE FROM course_enrollments e USING courses c
               WHERE c.id = e.course_id AND e.course_id = %s AND e.student_id = %s
               RETURNING c.course_name""",
            (course_id, user["id"]),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, "你沒有選這門課")
        return {"dropped": course_id, "course_name": row["course_name"]}


@router.post("/api/schedule/enrollments/{course_id}/ack")
def ack_course_change(course_id: int, request: Request):
    """學生按「我知道了」：把快照更新為課程目前的時間與教室，「已異動」標示就會消失。"""
    user = require_student(request)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE course_enrollments e
               SET snap_course_date = c.course_date, snap_repeat_until = c.repeat_until,
                   snap_start_time = c.start_time, snap_end_time = c.end_time,
                   snap_room_id = c.assigned_room_id
               FROM courses c
               WHERE c.id = e.course_id AND e.course_id = %s AND e.student_id = %s
               RETURNING e.id""",
            (course_id, user["id"]),
        )
        if not cur.fetchone():
            raise HTTPException(404, "你沒有選這門課")
    return {"acknowledged": course_id}


@router.get("/api/schedule/my-events")
def my_calendar_events(request: Request, start: date, end: date):
    """我的課表：把自己已選的課程展開成 [start, end) 期間內的每一次上課，並標示該次是否衝突。"""
    user = require_student(request)
    if end <= start or (end - start).days > 62:
        raise HTTPException(400, "查詢的日期範圍不正確")
    today = date.today()
    with get_conn() as conn, conn.cursor() as cur:
        mine = my_enrolled_rows(cur, user["id"])
        cancelled = load_cancellations(cur, [r["id"] for r in mine], since=start)
    events = []
    for row in mine:
        course = student_course(row, mine, today)
        for d in occurrences(row, start, end):
            off = cancelled.get(row["id"], {}).get(d)
            # 這次或對方那次停課，就不算時間衝突
            reasons = [f"與「{c['course_name']}」時間衝突" for c in course["conflicts"]
                       if off is None and c["overlap_start"] <= d <= c["overlap_end"]
                       and d not in cancelled.get(c["course_id"], {})]
            events.append({
                "cancelled": off is not None,
                "cancel_reason": off or None,
                "conflict": bool(reasons),
                "conflict_reasons": reasons,
                "id": f"{row['id']}_{d.isoformat()}",
                "course_id": row["id"],
                "date": d,
                "start": f"{d.isoformat()}T{_hm(row['start_time'])}",
                "end": f"{d.isoformat()}T{_hm(row['end_time'])}",
                "course": course,
            })
    return events


# ---------------------------------------------------------------------------
# 我的課表匯出：行事曆檔（.ics，可匯入 Google 日曆、Apple 行事曆、Outlook）
# ---------------------------------------------------------------------------
ICS_HEADER = [
    "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//NCNU 1151se//Schedule//ZH-TW", "CALSCALE:GREGORIAN",
    "METHOD:PUBLISH", "X-WR-CALNAME:我的課表", "X-WR-TIMEZONE:Asia/Taipei",
    "BEGIN:VTIMEZONE", "TZID:Asia/Taipei", "BEGIN:STANDARD", "DTSTART:19700101T000000",
    "TZOFFSETFROM:+0800", "TZOFFSETTO:+0800", "TZNAME:CST", "END:STANDARD", "END:VTIMEZONE",
]


def ics_escape(text) -> str:
    """行事曆檔的特殊字元跳脫；換行一律變成 \\n，使用者輸入的內容不會多出新的欄位。"""
    s = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def ics_fold(line: str) -> str:
    """行事曆檔規定每行最多 75 bytes，超過要折行（下一行以空白開頭），且不能切斷中文字。"""
    parts, cur, size, limit = [], "", 0, 75
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > limit:
            parts.append(cur)
            cur, size, limit = "", 0, 74      # 續行開頭的空白也算 1 byte
        cur += ch
        size += n
    parts.append(cur)
    return "\r\n ".join(parts)


def build_ics(courses: list, now: datetime, cancelled: Optional[dict] = None) -> str:
    """每門課一個事件；每週重複的課程用 RRULE 表示，停課的那幾次用 EXDATE 排除。"""
    cancelled = cancelled or {}
    lines = list(ICS_HEADER)
    stamp = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for c in courses:
        off = cancelled.get(c["id"], {})
        if not c["repeat_until"] and c["course_date"] in off:
            continue                              # 單次課程停課：不匯出
        day = c["course_date"].strftime("%Y%m%d")
        assigned = c["status"] == "assigned"
        room = " ".join(x for x in (c["assigned_room_code"], c["assigned_room_name"]) if x) if assigned else "教室待排定"
        desc = f"授課老師：{c['teacher_name']}\n節次：{time_text(c['start_time'], c['end_time'])}"
        if c.get("department"):
            desc += f"\n開課系所：{c['department']}"
        lines += [
            "BEGIN:VEVENT",
            f"UID:course-{c['id']}@1151se-final",
            f"DTSTAMP:{stamp}",
            f"DTSTART;TZID=Asia/Taipei:{day}T{c['start_time'].strftime('%H%M%S')}",
            f"DTEND;TZID=Asia/Taipei:{day}T{c['end_time'].strftime('%H%M%S')}",
        ]
        if c["repeat_until"]:
            weeks = (c["repeat_until"] - c["course_date"]).days // 7 + 1
            lines.append(f"RRULE:FREQ=WEEKLY;COUNT={weeks}")
            lines += [f"EXDATE;TZID=Asia/Taipei:{d.strftime('%Y%m%d')}T{c['start_time'].strftime('%H%M%S')}"
                      for d in sorted(off)]
        lines += [
            f"SUMMARY:{ics_escape(c['course_name'])}",
            f"LOCATION:{ics_escape(room)}",
            f"DESCRIPTION:{ics_escape(desc)}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(ics_fold(x) for x in lines) + "\r\n"


@router.get("/api/schedule/my-calendar.ics")
def export_my_calendar(request: Request):
    """學生下載自己已選課程的行事曆檔。"""
    user = require_student(request)
    with get_conn() as conn, conn.cursor() as cur:
        mine = my_enrolled_rows(cur, user["id"])
        cancelled = load_cancellations(cur, [r["id"] for r in mine])
    if not mine:
        raise HTTPException(404, "你還沒有選課，沒有課表可以匯出")
    return Response(
        content=build_ics(mine, datetime.now(timezone.utc), cancelled),
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="my-timetable.ics"'},
    )
