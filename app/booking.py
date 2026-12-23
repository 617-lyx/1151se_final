"""
模組二：空間與物品預約借用

功能
- 登入後可申請空間時段與教學器材借用（自動檢查與已核准借用、以及模組三已排定課程的時段重疊）
- 查詢某教室某一天的可借用狀況（申請前即時提示是否會衝突）
- 申請人本人或管理員可取消尚在待審核／已核准狀態的預約
- 管理員（session 中 role == 'admin'）可審核（核准／退件）與器材領還（借出／歸還）
- 核准一筆借用時，同一教室、時間重疊、仍在待審核的其他申請會自動退件並註明原因
- 「待審核」的申請可以直接取消；「已核准」後要取消，需填寫原因送出取消申請，由管理員同意後才取消
- 不開放借用（rooms.bookable = FALSE）或隱藏（rooms.hidden）的空間不能申請
- 器材有庫存總量（equipment 表，管理員可調整）；申請與核准時都會檢查該時段剩餘數量
  已核准／借出中的借用才會佔用庫存，借出後逾時未歸還的器材也算在外借中；待審核只做提示
- 逾時未還：借出中，且超過結束時間 15 分鐘（寬限時間）。逾時者歸還前不能送出新的申請，
  已核准的其他借用不受影響；借出與歸還時間會記錄下來，歸還後仍查得到是否逾時

規則
- 借用日期不能早於今天，最遠可預約 180 天後；時段限 08:00–22:00，且結束時間要晚於開始時間
- 一般使用者只看得到自己的借用紀錄；管理員看得到全部
- 「檢查 → 寫入」以 PostgreSQL advisory lock 包住，同一教室的申請／核准會依序處理，避免同時送出造成重複預約
- 核准時先取得模組三排定教室用的鎖，避免「排課」和「核准借用」同時進行，把同一間教室給了兩邊
"""
import re
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

try:
    from app.db import get_conn
except ImportError:
    from db import get_conn

# 匯入模組三的課程衝突檢查函式與排課的鎖（支援不同啟動目錄）
try:
    from app.schedule import ASSIGN_LOCK_KEY, find_course_conflicts
except ImportError:
    try:
        from schedule import ASSIGN_LOCK_KEY, find_course_conflicts
    except ImportError:
        ASSIGN_LOCK_KEY = find_course_conflicts = None

router = APIRouter()

BASE_DIR = Path(__file__).resolve().parent
TEMPLATE_DIR = BASE_DIR / "templates" if (BASE_DIR / "templates").exists() else BASE_DIR.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATE_DIR))

TW_TZ = timezone(timedelta(hours=8))
OPEN_TIME, CLOSE_TIME = time(8, 0), time(22, 0)
MAX_DAYS_AHEAD = 180
OVERDUE_GRACE_MIN = 15                       # 逾時寬限：結束後幾分鐘內歸還不算逾時
KEY_ITEM = "鑰匙"                              # 教室鑰匙：跟著教室借，不算庫存
DEFAULT_EQUIPMENT = [("投影筆", 5), ("筆電", 10), ("麥克風", 4), ("HDMI 轉接頭", 6), ("延長線", 6)]
MAX_QTY = 20                                 # 單筆申請同一器材最多借幾個
ACTIVE = ("approved", "borrowed")            # 確定會使用該空間的狀態
BOOKING_LOCK_KEY = 20001                     # advisory lock：(BOOKING_LOCK_KEY, room_id)
EQUIP_LOCK_KEY = 20002                       # advisory lock：器材庫存的檢查與寫入依序處理

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS equipment (
    name       VARCHAR(50) PRIMARY KEY,
    total      INT NOT NULL CHECK (total >= 0),
    sort_order INT NOT NULL DEFAULT 0,
    active     BOOLEAN NOT NULL DEFAULT TRUE,
    note       TEXT
);
ALTER TABLE booking_items ADD COLUMN IF NOT EXISTS quantity INT NOT NULL DEFAULT 1;
-- 已核准後要取消：使用者送出取消申請（原因），由管理員同意或不同意
ALTER TABLE bookings ADD COLUMN IF NOT EXISTS cancel_reason       TEXT;
ALTER TABLE bookings ADD COLUMN IF NOT EXISTS cancel_requested_at TIMESTAMPTZ;
ALTER TABLE bookings ADD COLUMN IF NOT EXISTS cancel_reply        TEXT;
-- 實際借出、歸還的時間（這個功能上線前的舊紀錄為 NULL）
ALTER TABLE bookings ADD COLUMN IF NOT EXISTS borrowed_at         TIMESTAMPTZ;
ALTER TABLE bookings ADD COLUMN IF NOT EXISTS returned_at         TIMESTAMPTZ;
"""


def ensure_schema():
    """建立器材庫存表、借用物品數量欄位；第一次建立時放入預設器材（可重複執行）。"""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(SCHEMA_SQL)
        cur.execute("SELECT COUNT(*) AS n FROM equipment")
        if cur.fetchone()["n"] == 0:
            for i, (name, total) in enumerate(DEFAULT_EQUIPMENT):
                cur.execute("INSERT INTO equipment (name, total, sort_order) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                            (name, total, i))


def today_tw() -> date:
    return datetime.now(TW_TZ).date()


def require_login(request: Request):
    user = request.session.get("user")
    if not user:
        raise HTTPException(status_code=401, detail="請先登入後再進行操作")
    return user


def require_admin(request: Request):
    user = request.session.get("user")
    if not user or user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="權限不足：僅空間管理員可執行此操作")
    return user


def courses_ready(cur) -> bool:
    cur.execute("SELECT to_regclass('public.courses') IS NOT NULL AS ok")
    return cur.fetchone()["ok"]


def check_course_conflict(cur, room_id: int, booking_date: date, start_time: time, end_time: time):
    """檢查該教室與時段是否與模組三「已排定」的課程（含每週重複）重疊。
    只有模組三的資料表還沒建立時才略過；其他查詢錯誤一律擋下，不會默默放行。"""
    if not find_course_conflicts or not courses_ready(cur):
        return
    conflicts = find_course_conflicts(room_id, booking_date, start_time, end_time, cur=cur)
    if conflicts:
        c = conflicts[0]
        raise HTTPException(
            status_code=409,
            detail=f"該時段已排定課程「{c['course_name']}」（{c['teacher_name']}，"
                   f"{c['start_time'].strftime('%H:%M')}–{c['end_time'].strftime('%H:%M')}），無法借用",
        )


def find_active_overlap(cur, room_id: int, booking_date: date, start_time: time, end_time: time,
                        exclude_id: Optional[int] = None):
    cur.execute(
        """SELECT b.id, b.start_time, b.end_time, u.name AS user_name
           FROM bookings b JOIN users u ON u.id = b.user_id
           WHERE b.room_id = %s AND b.booking_date = %s AND b.status IN ('approved', 'borrowed')
             AND b.id <> %s AND NOT (b.end_time <= %s OR b.start_time >= %s)
           ORDER BY b.start_time LIMIT 1""",
        (room_id, booking_date, exclude_id or 0, start_time, end_time),
    )
    return cur.fetchone()


def lock_room(cur, room_id: Optional[int]):
    if room_id is not None:
        cur.execute("SELECT pg_advisory_xact_lock(%s, %s)", (BOOKING_LOCK_KEY, room_id))


def hm(t: time) -> str:
    return t.strftime("%H:%M")


# ---------------------------------------------------------------------------
# 逾時未還
# ---------------------------------------------------------------------------
def late_minutes(b: dict, now: datetime) -> int:
    """逾時幾分鐘（從結束時間起算）；沒有逾時、還在寬限時間內、或沒有歸還時間的舊紀錄都回傳 0。"""
    if b["status"] == "borrowed":
        until = now
    elif b["status"] == "returned" and b.get("returned_at"):
        until = b["returned_at"]
    else:
        return 0
    end = datetime.combine(b["booking_date"], b["end_time"], tzinfo=TW_TZ)
    minutes = int((until - end).total_seconds() // 60)
    return minutes if minutes > OVERDUE_GRACE_MIN else 0


def late_text(minutes: int) -> str:
    if minutes < 60:
        return f"{minutes} 分鐘"
    if minutes < 24 * 60:
        return f"{minutes // 60} 小時"
    return f"{minutes // (24 * 60)} 天"


def find_overdue(cur, user_id: Optional[int] = None) -> list:
    """目前逾時未還的借用，逾時最久的在前面；給 user_id 就只查那個人的。"""
    cur.execute(
        """SELECT b.id, b.status, b.booking_date, b.end_time, COALESCE(r.room_code, '僅借物品') AS room_code
           FROM bookings b LEFT JOIN rooms r ON r.id = b.room_id
           WHERE b.status = 'borrowed' AND (%(uid)s::INT IS NULL OR b.user_id = %(uid)s)
           ORDER BY b.booking_date, b.end_time, b.id""",
        {"uid": user_id},
    )
    now = datetime.now(TW_TZ)
    out = []
    for b in cur.fetchall():
        minutes = late_minutes(b, now)
        if minutes:
            out.append({"id": b["id"], "room_code": b["room_code"], "booking_date": b["booking_date"],
                        "end_time": hm(b["end_time"]), "late_text": late_text(minutes)})
    return out


def check_no_overdue(cur, user_id: int):
    """有逾時未還的借用時，不能再送出新的申請。"""
    late = find_overdue(cur, user_id)
    if late:
        b = late[0]
        raise HTTPException(
            409, f"你有 {len(late)} 筆逾時未還的借用（#{b['id']} {b['room_code']}，{b['booking_date']} {b['end_time']} 到期），"
                 "請先歸還，管理員確認後就能再申請")


# ---------------------------------------------------------------------------
# 器材庫存
# ---------------------------------------------------------------------------
def equipment_stock(cur, d: date, start: time, end: time, exclude_id: int = 0) -> list:
    """每項器材在 d 日 start～end 的庫存狀況。
    used：已核准／借出中且時間重疊，加上借出後尚未歸還（逾時）的數量；pending：時間重疊的待審核數量。"""
    cur.execute(
        """SELECT e.name, e.total, e.note,
                  COALESCE(SUM(bi.quantity) FILTER (WHERE b.status IN ('approved', 'borrowed')), 0)::INT AS used,
                  COALESCE(SUM(bi.quantity) FILTER (WHERE b.status = 'pending'), 0)::INT AS pending
           FROM equipment e
           LEFT JOIN booking_items bi ON bi.item_name = e.name
           LEFT JOIN bookings b ON b.id = bi.booking_id AND b.id <> %(ex)s AND (
                (b.booking_date = %(d)s AND b.status IN ('pending', 'approved', 'borrowed')
                 AND NOT (b.end_time <= %(s)s OR b.start_time >= %(e)s))
             OR (b.status = 'borrowed' AND (b.booking_date < %(d)s OR (b.booking_date = %(d)s AND b.end_time <= %(s)s))))
           WHERE e.active
           GROUP BY e.name, e.total, e.note, e.sort_order
           ORDER BY e.sort_order, e.name""",
        {"d": d, "s": start, "e": end, "ex": exclude_id},
    )
    out = []
    for r in cur.fetchall():
        r["available"] = max(r["total"] - r["used"], 0)
        out.append(r)
    return out


def normalize_items(cur, names: List[str], qty: Dict[str, int], has_room: bool) -> Dict[str, int]:
    """整理申請的物品與數量，檢查是否為目前開放借用的器材。"""
    cur.execute("SELECT name, total FROM equipment WHERE active")
    totals = {r["name"]: r["total"] for r in cur.fetchall()}
    out: Dict[str, int] = {}
    for raw in names:
        name = (raw or "").strip()
        if not name or name in out:
            continue
        if name != KEY_ITEM and name not in totals:
            raise HTTPException(400, f"不支援的借用物品：{name}")
        raw_n = qty.get(name, 1)
        n = 1 if raw_n is None else int(raw_n)
        if name == KEY_ITEM:
            if not has_room:
                raise HTTPException(400, "教室鑰匙需搭配借用教室，僅借用物品時不能借鑰匙")
            n = 1
        if n < 1 or n > MAX_QTY:
            raise HTTPException(400, f"{name} 的數量需介於 1～{MAX_QTY}")
        if name != KEY_ITEM and n > totals[name]:
            raise HTTPException(400, f"{name} 總共只有 {totals[name]} 個，請減少數量")
        out[name] = n
    if has_room and KEY_ITEM not in out:
        out = {KEY_ITEM: 1, **out}        # 借教室一定附鑰匙
    return out


def check_stock(cur, items: Dict[str, int], d: date, start: time, end: time, exclude_id: int = 0):
    """庫存不足就擋下（呼叫前請先取得 EQUIP_LOCK_KEY 鎖）。"""
    want = {k: v for k, v in items.items() if k != KEY_ITEM}
    if not want:
        return
    stock = {r["name"]: r for r in equipment_stock(cur, d, start, end, exclude_id)}
    for name, n in want.items():
        r = stock.get(name)
        avail = r["available"] if r else 0
        if n > avail:
            raise HTTPException(409, f"{name} 在 {hm(start)}–{hm(end)} 只剩 {avail} 個可借（你申請 {n} 個），請減少數量或改選其他時段")


def lock_equipment(cur):
    cur.execute("SELECT pg_advisory_xact_lock(%s, 0)", (EQUIP_LOCK_KEY,))


ITEMS_AGG = ("COALESCE(array_agg(bi.item_name || CASE WHEN bi.quantity > 1 THEN ' ×' || bi.quantity ELSE '' END "
             "ORDER BY bi.id) FILTER (WHERE bi.item_name IS NOT NULL), '{}')")


# ---------------------------------------------------------------------------
# 資料模型
# ---------------------------------------------------------------------------
class BookingIn(BaseModel):
    room_code: Optional[str] = None
    user_id: Optional[int] = None          # 舊版前端會送，後端一律以登入者為準
    booking_date: date
    start_time: time
    end_time: time
    items: List[str] = []
    quantities: Dict[str, int] = {}        # 器材數量，例如 {"筆電": 2}；沒給就是 1


class CancelIn(BaseModel):
    reason: Optional[str] = Field(None, max_length=300)


class CancelReviewIn(BaseModel):
    approved: bool
    comment: Optional[str] = Field(None, max_length=300)


class EquipmentIn(BaseModel):
    name: Optional[str] = Field(None, max_length=50)
    total: int = Field(..., ge=0, le=999)
    note: Optional[str] = Field(None, max_length=200)
    active: bool = True


class ReviewIn(BaseModel):
    approved: bool
    comment: str = Field("", max_length=300)


# ---------------------------------------------------------------------------
# 頁面路由
# ---------------------------------------------------------------------------
@router.get("/booking", response_class=HTMLResponse)
def booking_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="booking.html",
        context={"user": request.session.get("user"),
                 "today": today_tw().isoformat(),
                 "max_date": (today_tw() + timedelta(days=MAX_DAYS_AHEAD)).isoformat()},
    )


# ---------------------------------------------------------------------------
# 查詢 API
# ---------------------------------------------------------------------------
@router.get("/api/rooms")
def get_rooms():
    """空間清單（公開資訊，模組一也會顯示）。"""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, room_code, name FROM rooms ORDER BY room_code")
        return cur.fetchall()


def expand_courses(cur, room_code: str, start: date, end: date) -> list:
    """某教室在 start～end 之間「已排定」的課程，每週重複的課會展開成每一次上課。
    單次停課的那一次 cancelled = True（教室仍保留，不能借用）。"""
    if not courses_ready(cur):
        return []
    cur.execute(
        """SELECT c.course_name, c.course_date, c.repeat_weekly, c.repeat_until,
                  c.start_time, c.end_time, u.name AS teacher_name,
                  ARRAY(SELECT x.class_date FROM course_cancellations x WHERE x.course_id = c.id) AS off_dates
           FROM courses c
           JOIN rooms r ON c.assigned_room_id = r.id
           JOIN users u ON c.teacher_id = u.id
           WHERE r.room_code = %s AND c.status = 'assigned'
             AND c.course_date <= %s AND COALESCE(c.repeat_until, c.course_date) >= %s""",
        (room_code, end, start),
    )
    out = []
    for c in cur.fetchall():
        d = c["course_date"]
        last = c["repeat_until"] if c["repeat_weekly"] and c["repeat_until"] else c["course_date"]
        if d < start and c["repeat_weekly"]:
            d += timedelta(days=7 * -(-(start - d).days // 7))
        while d <= last and d <= end:
            if d >= start:
                out.append({
                    "booking_date": d, "start_time": c["start_time"], "end_time": c["end_time"],
                    "user_name": c["teacher_name"], "status": "course", "source": "course", "title": c["course_name"],
                    "cancelled": d in c["off_dates"],
                })
            if not c["repeat_weekly"]:
                break
            d += timedelta(days=7)
    return out


@router.get("/api/week")
def get_week(room_code: str, request: Request, week_start: Optional[date] = None):
    """某教室一週的借用與課程。非管理員只看得到自己的申請人姓名，其他人顯示「已有人預約」。"""
    user = require_login(request)
    today = today_tw()
    start = week_start or (today - timedelta(days=today.weekday()))
    start -= timedelta(days=start.weekday())
    end = start + timedelta(days=6)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT b.id, b.user_id, b.booking_date, b.start_time, b.end_time,
                      u.name AS user_name, b.status, 'booking' AS source, NULL::TEXT AS title
               FROM bookings b
               JOIN rooms r ON b.room_id = r.id
               JOIN users u ON b.user_id = u.id
               WHERE r.room_code = %s AND b.booking_date BETWEEN %s AND %s
                 AND b.status NOT IN ('rejected', 'cancelled')
               ORDER BY b.booking_date, b.start_time""",
            (room_code, start, end),
        )
        items = list(cur.fetchall())
        items += expand_courses(cur, room_code, start, end)
    if user.get("role") != "admin":
        for it in items:
            if it["source"] == "booking" and it.get("user_id") != user["id"]:
                it["user_name"] = "其他使用者"
    items.sort(key=lambda x: (x["booking_date"], x["start_time"]))
    return {"week_start": start, "week_end": end, "today": today, "items": items}


@router.get("/api/availability")
def availability(room_code: str, booking_date: date, request: Request):
    """申請前即時檢查：某教室某一天已被佔用的時段（已核准／借出中借用、已排定課程）與待審核申請。"""
    user = require_login(request)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT b.id, b.user_id, b.start_time, b.end_time, b.status
               FROM bookings b JOIN rooms r ON r.id = b.room_id
               WHERE r.room_code = %s AND b.booking_date = %s
                 AND b.status IN ('pending', 'approved', 'borrowed')
               ORDER BY b.start_time""",
            (room_code, booking_date),
        )
        rows = cur.fetchall()
        courses = expand_courses(cur, room_code, booking_date, booking_date)
    busy = [{"start": hm(r["start_time"]), "end": hm(r["end_time"]), "kind": "booking",
             "mine": r["user_id"] == user["id"]} for r in rows if r["status"] in ACTIVE]
    busy += [{"start": hm(c["start_time"]), "end": hm(c["end_time"]), "kind": "course", "title": c["title"],
              "cancelled": c["cancelled"]}
             for c in courses]
    pending = [{"start": hm(r["start_time"]), "end": hm(r["end_time"]), "mine": r["user_id"] == user["id"]}
               for r in rows if r["status"] == "pending"]
    return {"busy": sorted(busy, key=lambda x: x["start"]), "pending": pending,
            "open": hm(OPEN_TIME), "close": hm(CLOSE_TIME)}


# ---------------------------------------------------------------------------
# 申請、取消
# ---------------------------------------------------------------------------
@router.post("/api/bookings")
def create_booking(data: BookingIn, request: Request):
    user = require_login(request)
    today = today_tw()
    if data.booking_date < today:
        raise HTTPException(400, "不能預約過去的日期")
    if data.booking_date > today + timedelta(days=MAX_DAYS_AHEAD):
        raise HTTPException(400, f"最遠只能預約 {MAX_DAYS_AHEAD} 天內的日期")
    if data.end_time <= data.start_time:
        raise HTTPException(400, "結束時間要晚於開始時間")
    if data.start_time < OPEN_TIME or data.end_time > CLOSE_TIME:
        raise HTTPException(400, f"可借用時段為 {hm(OPEN_TIME)}–{hm(CLOSE_TIME)}")
    if data.booking_date == today and data.start_time < datetime.now(TW_TZ).time():
        raise HTTPException(400, "開始時間已經過了，請選擇之後的時段")
    is_item_only = not data.room_code
    if is_item_only and not any(i and i.strip() for i in data.items):
        raise HTTPException(400, "僅借用物品時，請至少勾選一項器材")

    with get_conn() as conn, conn.cursor() as cur:
        check_no_overdue(cur, user["id"])
        items = normalize_items(cur, data.items, data.quantities, not is_item_only)
        room_id = None
        if not is_item_only:
            cur.execute("SELECT id, bookable, hidden FROM rooms WHERE room_code = %s", (data.room_code,))
            room = cur.fetchone()
            if not room or room["hidden"]:
                raise HTTPException(404, "找不到這間教室，可能已被管理員刪除，請重新整理頁面")
            if not room["bookable"]:
                raise HTTPException(400, f"{data.room_code} 不開放借用")
            room_id = room["id"]
            lock_room(cur, room_id)
            check_course_conflict(cur, room_id, data.booking_date, data.start_time, data.end_time)
            hit = find_active_overlap(cur, room_id, data.booking_date, data.start_time, data.end_time)
            if hit:
                raise HTTPException(409, f"{hm(hit['start_time'])}–{hm(hit['end_time'])} 已有核准的借用，請改選其他時段")
        if any(k != KEY_ITEM for k in items):
            lock_equipment(cur)
            check_stock(cur, items, data.booking_date, data.start_time, data.end_time)

        cur.execute(
            """INSERT INTO bookings (room_id, user_id, booking_date, start_time, end_time)
               VALUES (%s, %s, %s, %s, %s) RETURNING id""",
            (room_id, user["id"], data.booking_date, data.start_time, data.end_time),
        )
        booking_id = cur.fetchone()["id"]
        for item, n in items.items():
            cur.execute("INSERT INTO booking_items (booking_id, item_name, quantity) VALUES (%s, %s, %s)",
                        (booking_id, item, n))
        return {"id": booking_id, "status": "pending"}


@router.get("/api/bookings")
def list_bookings(request: Request):
    """借用紀錄：一般使用者只看得到自己的；管理員看全部，並附上已排定課程供對照。"""
    user = require_login(request)
    admin = user.get("role") == "admin"
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            f"""SELECT b.*, COALESCE(r.room_code, '僅借物品') AS room_code, u.name AS user_name,
                       {ITEMS_AGG} AS items,
                       'booking' AS source, NULL::TEXT AS title
                FROM bookings b
                LEFT JOIN rooms r ON b.room_id = r.id
                JOIN users u ON b.user_id = u.id
                LEFT JOIN booking_items bi ON b.id = bi.booking_id
                {"" if admin else "WHERE b.user_id = %(uid)s"}
                GROUP BY b.id, r.room_code, u.name
                ORDER BY b.booking_date DESC, b.start_time DESC, b.id DESC""",
            {"uid": user["id"]},
        )
        bookings = list(cur.fetchall())
        now = datetime.now(TW_TZ)
        for b in bookings:
            minutes = late_minutes(b, now)
            b["overdue"] = bool(minutes) and b["status"] == "borrowed"    # 現在逾時未還
            b["late_text"] = late_text(minutes) if minutes else None       # 已歸還的也會顯示當時逾時多久

        courses = []
        if admin and courses_ready(cur):
            cur.execute(
                """SELECT c.id, c.course_name, c.course_date, c.repeat_until,
                          c.start_time, c.end_time, r.room_code, u.name AS teacher_name
                   FROM courses c
                   JOIN rooms r ON c.assigned_room_id = r.id
                   JOIN users u ON c.teacher_id = u.id
                   WHERE c.status = 'assigned'
                   ORDER BY c.course_date DESC, c.start_time ASC"""
            )
            for c in cur.fetchall():
                date_str = str(c["course_date"])
                if c["repeat_until"] and c["repeat_until"] != c["course_date"]:
                    date_str = f"{c['course_date']} ～ {c['repeat_until']} (每週)"
                courses.append({
                    "id": f"C-{c['id']}", "room_code": c["room_code"], "user_id": None,
                    "user_name": c["teacher_name"], "booking_date": date_str,
                    "start_time": c["start_time"], "end_time": c["end_time"], "items": [],
                    "status": "course", "source": "course", "title": c["course_name"], "review_comment": None,
                })
        return bookings + courses


@router.get("/api/bookings/pending-count")
def booking_pending_count(request: Request):
    """導覽列提示用：管理員目前要處理幾筆（待審核申請＋已核准後的取消申請）。"""
    require_admin(request)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT COUNT(*) FILTER (WHERE status = 'pending')::INT AS pending,
                      COUNT(*) FILTER (WHERE status = 'approved' AND cancel_requested_at IS NOT NULL)::INT AS cancel_requests
               FROM bookings"""
        )
        return cur.fetchone()


@router.post("/api/bookings/{booking_id}/cancel")
def cancel_booking(booking_id: int, request: Request, data: Optional[CancelIn] = None):
    """待審核：直接取消。已核准：一般使用者要填原因送出「取消申請」，等管理員同意；管理員可直接取消。"""
    user = require_login(request)
    admin = user.get("role") == "admin"
    reason = ((data.reason if data else None) or "").strip()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT user_id, status, cancel_requested_at FROM bookings WHERE id = %s FOR UPDATE", (booking_id,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, "找不到該筆預約")
        if row["user_id"] != user["id"] and not admin:
            raise HTTPException(403, "權限不足：只能取消自己的預約")
        if row["status"] == "pending":
            cur.execute("UPDATE bookings SET status = 'cancelled' WHERE id = %s", (booking_id,))
            return {"id": booking_id, "status": "cancelled"}
        if row["status"] != "approved":
            raise HTTPException(400, "僅「待審核」或「已核准」的預約可以取消（狀態可能已被更新，請重新整理）")
        if admin:
            cur.execute("""UPDATE bookings SET status = 'cancelled', cancel_reason = COALESCE(NULLIF(%s, ''), cancel_reason),
                                  cancel_requested_at = NULL WHERE id = %s""", (reason, booking_id))
            return {"id": booking_id, "status": "cancelled"}
        if row["cancel_requested_at"]:
            raise HTTPException(409, "已經送出取消申請，請等待管理員處理")
        if len(reason) < 2:
            raise HTTPException(400, "已核准的借用要取消，請填寫取消原因")
        cur.execute("""UPDATE bookings SET cancel_reason = %s, cancel_requested_at = now(), cancel_reply = NULL
                       WHERE id = %s""", (reason, booking_id))
        return {"id": booking_id, "status": "approved", "cancel_requested": True}


@router.post("/api/bookings/{booking_id}/cancel-request/withdraw")
def withdraw_cancel_request(booking_id: int, request: Request):
    """使用者撤回自己的取消申請（借用維持已核准）。"""
    user = require_login(request)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("""UPDATE bookings SET cancel_requested_at = NULL, cancel_reason = NULL
                       WHERE id = %s AND user_id = %s AND status = 'approved' AND cancel_requested_at IS NOT NULL
                       RETURNING id""", (booking_id, user["id"]))
        if not cur.fetchone():
            raise HTTPException(400, "沒有可撤回的取消申請（可能已被管理員處理，請重新整理）")
        return {"id": booking_id, "status": "approved"}


@router.post("/api/bookings/{booking_id}/cancel-review")
def review_cancel_request(booking_id: int, data: CancelReviewIn, request: Request):
    """管理員處理取消申請：同意 → 取消；不同意 → 維持已核准並附上說明。"""
    require_admin(request)
    comment = (data.comment or "").strip() or None
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT status, cancel_requested_at FROM bookings WHERE id = %s FOR UPDATE", (booking_id,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, "找不到該筆預約")
        if row["status"] != "approved" or not row["cancel_requested_at"]:
            raise HTTPException(400, "這筆借用目前沒有待處理的取消申請，請重新整理")
        if data.approved:
            cur.execute("""UPDATE bookings SET status = 'cancelled', cancel_requested_at = NULL, cancel_reply = %s
                           WHERE id = %s""", (comment, booking_id))
            return {"id": booking_id, "status": "cancelled"}
        if not comment:
            raise HTTPException(400, "不同意取消時，請填寫說明讓申請人知道原因")
        cur.execute("UPDATE bookings SET cancel_requested_at = NULL, cancel_reply = %s WHERE id = %s",
                    (comment, booking_id))
        return {"id": booking_id, "status": "approved"}


# ---------------------------------------------------------------------------
# 管理操作 API（僅限空間管理員 admin）
# ---------------------------------------------------------------------------
@router.post("/api/bookings/{booking_id}/review")
def review_booking(booking_id: int, data: ReviewIn, request: Request):
    require_admin(request)
    comment = data.comment.strip()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT room_id FROM bookings WHERE id = %s", (booking_id,))
        first = cur.fetchone()
        if not first:
            raise HTTPException(404, "找不到該筆預約")
        if data.approved and first["room_id"] is not None and ASSIGN_LOCK_KEY:
            # 和模組三排定教室依序處理；一定要在 lock_room 之前取得，順序固定才不會互相等待
            cur.execute("SELECT pg_advisory_xact_lock(%s)", (ASSIGN_LOCK_KEY,))
        lock_room(cur, first["room_id"])        # 同一教室的核准依序處理
        cur.execute(
            "SELECT room_id, booking_date, start_time, end_time, status FROM bookings WHERE id = %s FOR UPDATE",
            (booking_id,),
        )
        row = cur.fetchone()
        if row["status"] != "pending":
            raise HTTPException(400, "這筆申請已經不是「待審核」狀態，可能已被處理，請重新整理")

        auto_rejected = []
        if data.approved:
            cur.execute("SELECT item_name, quantity FROM booking_items WHERE booking_id = %s", (booking_id,))
            want = {r["item_name"]: r["quantity"] for r in cur.fetchall()}
            if any(k != KEY_ITEM for k in want):
                lock_equipment(cur)
                try:
                    check_stock(cur, want, row["booking_date"], row["start_time"], row["end_time"], exclude_id=booking_id)
                except HTTPException as e:
                    raise HTTPException(409, "無法核准：" + e.detail)
        if data.approved and row["room_id"] is not None:
            check_course_conflict(cur, row["room_id"], row["booking_date"], row["start_time"], row["end_time"])
            hit = find_active_overlap(cur, row["room_id"], row["booking_date"], row["start_time"], row["end_time"],
                                      exclude_id=booking_id)
            if hit:
                raise HTTPException(
                    409, f"無法核准：{hm(hit['start_time'])}–{hm(hit['end_time'])} 已核准給 #{hit['id']}（{hit['user_name']}）")
            # 同一教室、時間重疊、仍在待審核的其他申請 → 自動退件
            cur.execute(
                """UPDATE bookings SET status = 'rejected', review_comment = %s
                   WHERE room_id = %s AND booking_date = %s AND status = 'pending' AND id <> %s
                     AND NOT (end_time <= %s OR start_time >= %s)
                   RETURNING id""",
                (f"系統自動退件：此時段已核准給其他申請（#{booking_id}），請改選其他時段",
                 row["room_id"], row["booking_date"], booking_id, row["start_time"], row["end_time"]),
            )
            auto_rejected = [r["id"] for r in cur.fetchall()]

        status = "approved" if data.approved else "rejected"
        cur.execute("UPDATE bookings SET status = %s, review_comment = %s WHERE id = %s",
                    (status, comment or None, booking_id))
        return {"id": booking_id, "status": status, "auto_rejected": auto_rejected}


@router.post("/api/bookings/{booking_id}/{action}")
def handover(booking_id: int, action: str, request: Request):
    require_admin(request)
    if action not in ("borrow", "return"):
        raise HTTPException(400, "無效操作")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT status FROM bookings WHERE id = %s FOR UPDATE", (booking_id,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, "找不到該筆預約")
        if action == "borrow" and row["status"] != "approved":
            raise HTTPException(400, "僅已核准的預約可註記借出（狀態可能已被更新，請重新整理）")
        if action == "return" and row["status"] != "borrowed":
            raise HTTPException(400, "僅借出中的預約可確認歸還（狀態可能已被更新，請重新整理）")
        status = "borrowed" if action == "borrow" else "returned"
        if action == "borrow":
            cur.execute("UPDATE bookings SET status = %s, borrowed_at = now() WHERE id = %s", (status, booking_id))
        else:
            cur.execute("UPDATE bookings SET status = %s, returned_at = now() WHERE id = %s", (status, booking_id))
        return {"id": booking_id, "status": status}


# ---------------------------------------------------------------------------
# 器材庫存 API
# ---------------------------------------------------------------------------
@router.get("/api/equipment")
def get_equipment(booking_date: Optional[date] = None, start_time: Optional[time] = None,
                  end_time: Optional[time] = None):
    """各器材在指定時段的剩餘數量（公開資訊）；沒給時段就看「現在起 1 小時」。"""
    now = datetime.now(TW_TZ)
    d = booking_date or now.date()
    s = start_time or (now.time().replace(second=0, microsecond=0) if d == now.date() else OPEN_TIME)
    e = end_time or (datetime.combine(d, s) + timedelta(hours=1)).time()
    if e <= s:
        e = time(23, 59)
    with get_conn() as conn, conn.cursor() as cur:
        rows = equipment_stock(cur, d, s, e)
    return {"booking_date": d, "start_time": hm(s), "end_time": hm(e), "key_item": KEY_ITEM,
            "items": [{"name": r["name"], "total": r["total"], "available": r["available"],
                       "pending": r["pending"], "note": r["note"]} for r in rows]}


@router.get("/api/equipment/all")
def list_equipment_admin(request: Request):
    require_admin(request)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("""SELECT e.*, (SELECT COUNT(*) FROM booking_items bi WHERE bi.item_name = e.name)::INT AS used_count
                       FROM equipment e ORDER BY e.active DESC, e.sort_order, e.name""")
        return cur.fetchall()


@router.post("/api/equipment")
def add_equipment(data: EquipmentIn, request: Request):
    require_admin(request)
    name = re.sub(r"\s+", " ", (data.name or "")).strip()
    if not name:
        raise HTTPException(400, "請輸入器材名稱")
    if name == KEY_ITEM:
        raise HTTPException(400, "鑰匙跟著教室借用，不需要設定庫存")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT active FROM equipment WHERE name = %s", (name,))
        old = cur.fetchone()
        if old and old["active"]:
            raise HTTPException(409, f"器材「{name}」已存在")
        cur.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 AS n FROM equipment")
        order = cur.fetchone()["n"]
        cur.execute(
            """INSERT INTO equipment (name, total, note, sort_order, active) VALUES (%s, %s, %s, %s, TRUE)
               ON CONFLICT (name) DO UPDATE SET total = EXCLUDED.total, note = EXCLUDED.note, active = TRUE""",
            (name, data.total, (data.note or "").strip() or None, order))
        return {"name": name, "total": data.total}


@router.put("/api/equipment/{name}")
def update_equipment(name: str, data: EquipmentIn, request: Request):
    require_admin(request)
    with get_conn() as conn, conn.cursor() as cur:
        lock_equipment(cur)
        cur.execute("UPDATE equipment SET total = %s, note = %s, active = %s WHERE name = %s RETURNING name",
                    (data.total, (data.note or "").strip() or None, data.active, name))
        if not cur.fetchone():
            raise HTTPException(404, "找不到該器材")
        # 庫存調少時，提醒目前已核准的借用是否超過新的數量（不會自動取消）
        now = datetime.now(TW_TZ)
        cur.execute(
            """SELECT COALESCE(SUM(bi.quantity), 0)::INT AS n FROM booking_items bi JOIN bookings b ON b.id = bi.booking_id
               WHERE bi.item_name = %s AND (b.status = 'borrowed'
                     OR (b.status = 'approved' AND b.booking_date = %s AND b.start_time <= %s AND b.end_time > %s))""",
            (name, now.date(), now.time(), now.time()))
        out_now = cur.fetchone()["n"]
        return {"name": name, "total": data.total, "active": data.active, "in_use_now": out_now}


@router.delete("/api/equipment/{name}")
def delete_equipment(name: str, request: Request):
    """有借用紀錄的器材改為停止出借（保留紀錄）；從沒借過的直接刪除。"""
    require_admin(request)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*)::INT AS n FROM booking_items WHERE item_name = %s", (name,))
        if cur.fetchone()["n"]:
            cur.execute("UPDATE equipment SET active = FALSE WHERE name = %s RETURNING name", (name,))
            if not cur.fetchone():
                raise HTTPException(404, "找不到該器材")
            return {"name": name, "deleted": False, "active": False}
        cur.execute("DELETE FROM equipment WHERE name = %s RETURNING name", (name,))
        if not cur.fetchone():
            raise HTTPException(404, "找不到該器材")
        return {"name": name, "deleted": True}
