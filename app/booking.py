"""
模組二：空間與物品預約借用模組

功能
- 需登入後才能申請空間時段與教學器材借用（自動檢查與其他預約、以及模組三已排定課程的時段重疊）
- 查詢空間清單與本週借用狀況（若未登入僅顯示提示頁面）
- 申請人本人或管理員可取消尚在待審核／已核准狀態的預約
- 管理員（session 中 role == 'admin'）可執行審核（核准/退件）與器材領還（借出/歸還）
"""
import os
from pathlib import Path
from datetime import date, time, timedelta
from typing import List, Optional

import psycopg2
from psycopg2.extras import RealDictCursor
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

# 匯入模組三的課程衝突檢查函式（支援不同啟動目錄）
try:
    from app.schedule import find_course_conflicts
except ImportError:
    try:
        from schedule import find_course_conflicts
    except ImportError:
        find_course_conflicts = None

router = APIRouter()

BASE_DIR = Path(__file__).resolve().parent
TEMPLATE_DIR = BASE_DIR / "templates" if (BASE_DIR / "templates").exists() else BASE_DIR.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATE_DIR))


def get_conn():
    return psycopg2.connect(os.getenv("DATABASE_URL"), cursor_factory=RealDictCursor)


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


def check_course_conflict(room_id: int, booking_date: date, start_time: time, end_time: time):
    """檢查該教室與時段是否與模組三『已排定』的課程（含每週重複）重疊。"""
    if not find_course_conflicts:
        return
    try:
        conflicts = find_course_conflicts(room_id, booking_date, start_time, end_time)
    except Exception:
        # 若 courses 資料表尚未建立則略過，避免影響模組二單獨啟動
        return
    if conflicts:
        c = conflicts[0]
        s_str = c["start_time"].strftime("%H:%M")
        e_str = c["end_time"].strftime("%H:%M")
        raise HTTPException(
            status_code=409,
            detail=f"該時段已排定課程「{c['course_name']}」（{c['teacher_name']}，{s_str}-{e_str}），無法借用"
        )


# ---------------------------------------------------------------------------
# 資料模型
# ---------------------------------------------------------------------------
class BookingIn(BaseModel):
    room_code: Optional[str] = None
    user_id: Optional[int] = None
    booking_date: date
    start_time: time
    end_time: time
    items: List[str] = []


class ReviewIn(BaseModel):
    approved: bool
    comment: str = ""


# ---------------------------------------------------------------------------
# 頁面路由
# ---------------------------------------------------------------------------
@router.get("/booking", response_class=HTMLResponse)
def booking_page(request: Request):
    current_user = request.session.get("user")
    return templates.TemplateResponse(
        request=request,
        name="booking.html",
        context={"user": current_user}
    )


# ---------------------------------------------------------------------------
# 查詢與預約 API
# ---------------------------------------------------------------------------
@router.get("/api/rooms")
def get_rooms():
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM rooms ORDER BY room_code")
        return cur.fetchall()


@router.get("/api/week")
def get_week(room_code: str, week_start: Optional[date] = None):
    start = week_start or (date.today() - timedelta(days=date.today().weekday()))
    end = start + timedelta(days=6)
    with get_conn() as conn, conn.cursor() as cur:
        # 1. 取得該教室在本週的借用紀錄（模組二）
        cur.execute(
            """
            SELECT b.booking_date, b.start_time, b.end_time,
                   u.name AS user_name, b.status,
                   'booking' AS source, NULL::TEXT AS title
            FROM bookings b
            JOIN rooms r ON b.room_id = r.id
            JOIN users u ON b.user_id = u.id
            WHERE r.room_code = %s
              AND b.booking_date BETWEEN %s AND %s
              AND b.status NOT IN ('rejected', 'cancelled')
            ORDER BY b.booking_date, b.start_time
            """,
            (room_code, start, end),
        )
        items = list(cur.fetchall())

        # 2. 取得該教室在本週「已排定」的課程（模組三，含每週重複）
        try:
            cur.execute(
                """
                SELECT c.course_name, c.course_date, c.repeat_until,
                       c.start_time, c.end_time, u.name AS teacher_name
                FROM courses c
                JOIN rooms r ON c.assigned_room_id = r.id
                JOIN users u ON c.teacher_id = u.id
                WHERE r.room_code = %s
                  AND c.status = 'assigned'
                  AND c.course_date <= %s
                  AND COALESCE(c.repeat_until, c.course_date) >= %s
                """,
                (room_code, end, start),
            )
            for c in cur.fetchall():
                d = c["course_date"]
                last = c["repeat_until"] or c["course_date"]
                # 跳到本週（start）當天或之後的第一次上課日
                if d < start:
                    d += timedelta(days=7 * -(-(start - d).days // 7))
                while d <= last and d <= end:
                    items.append({
                        "booking_date": d,
                        "start_time": c["start_time"],
                        "end_time": c["end_time"],
                        "user_name": c["teacher_name"],
                        "status": "course",
                        "source": "course",
                        "title": c["course_name"],
                    })
                    d += timedelta(days=7)
        except Exception:
            # 若 courses 資料表尚未建立則略過，不影響原本的借用查詢
            pass

        # 3. 合併後依「日期、開始時間」排序
        items.sort(key=lambda x: (x["booking_date"], x["start_time"]))
        return items


@router.post("/api/bookings")
def create_booking(data: BookingIn, request: Request):
    user = require_login(request)
    if data.end_time <= data.start_time:
        raise HTTPException(400, "結束時間要晚於開始時間")

    # 判斷是否為單獨借工具
    is_item_only = not data.room_code or data.room_code == ""
    if is_item_only and not data.items:
        raise HTTPException(400, "僅借用物品時，請至少勾選一項器材")

    with get_conn() as conn, conn.cursor() as cur:
        room_id = None
        if not is_item_only:
            cur.execute("SELECT id FROM rooms WHERE room_code = %s", (data.room_code,))
            room = cur.fetchone()
            if not room:
                raise HTTPException(404, "找不到教室")
            room_id = room["id"]

            # 有借教室才需要檢查與排課／其他預約的時段重疊
            check_course_conflict(room_id, data.booking_date, data.start_time, data.end_time)

            cur.execute(
                """
                SELECT id FROM bookings
                WHERE room_id = %s
                  AND booking_date = %s
                  AND status IN ('approved', 'borrowed')
                  AND NOT (end_time <= %s OR start_time >= %s)
                """,
                (room_id, data.booking_date, data.start_time, data.end_time),
            )
            if cur.fetchone():
                raise HTTPException(409, "該時段已有核准或借出中的預約")

        cur.execute(
            """
            INSERT INTO bookings (room_id, user_id, booking_date, start_time, end_time)
            VALUES (%s, %s, %s, %s, %s) RETURNING id
            """,
            (room_id, user["id"], data.booking_date, data.start_time, data.end_time),
        )
        booking_id = cur.fetchone()["id"]
        for item in data.items:
            cur.execute(
                "INSERT INTO booking_items (booking_id, item_name) VALUES (%s, %s)",
                (booking_id, item),
            )
        return {"id": booking_id, "status": "pending"}


@router.get("/api/bookings")
def list_bookings():
    with get_conn() as conn, conn.cursor() as cur:
        # 1. 取得所有借用紀錄
        cur.execute(
            """
            SELECT b.*,
                   COALESCE(r.room_code, '僅借物品') AS room_code,
                   u.name AS user_name,
                   COALESCE(array_agg(bi.item_name) FILTER (WHERE bi.item_name IS NOT NULL), '{}') AS items,
                   'booking' AS source,
                   NULL::TEXT AS title
            FROM bookings b
            LEFT JOIN rooms r ON b.room_id = r.id
            JOIN users u ON b.user_id = u.id
            LEFT JOIN booking_items bi ON b.id = bi.booking_id
            GROUP BY b.id, r.room_code, u.name
            ORDER BY b.id DESC
            """
        )
        bookings = list(cur.fetchall())

        # 2. 取得模組三所有「已排定」的課程，合併進紀錄表
        courses = []
        try:
            cur.execute(
                """
                SELECT c.id, c.course_name, c.course_date, c.repeat_until,
                       c.start_time, c.end_time, r.room_code, u.name AS teacher_name
                FROM courses c
                JOIN rooms r ON c.assigned_room_id = r.id
                JOIN users u ON c.teacher_id = u.id
                WHERE c.status = 'assigned'
                ORDER BY c.course_date DESC, c.start_time ASC
                """
            )
            for c in cur.fetchall():
                date_str = str(c["course_date"])
                if c["repeat_until"] and c["repeat_until"] != c["course_date"]:
                    date_str = f"{c['course_date']} ～ {c['repeat_until']} (每週)"
                courses.append({
                    "id": f"C-{c['id']}",
                    "room_code": c["room_code"],
                    "user_id": None,
                    "user_name": c["teacher_name"],
                    "booking_date": date_str,
                    "start_time": c["start_time"],
                    "end_time": c["end_time"],
                    "items": [],
                    "status": "course",
                    "source": "course",
                    "title": c["course_name"],
                    "review_comment": None,
                })
        except Exception:
            # 若 courses 資料表尚未建立則略過
            pass

        return bookings + courses


@router.post("/api/bookings/{booking_id}/cancel")
def cancel_booking(booking_id: int, request: Request):
    user = require_login(request)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT user_id, status FROM bookings WHERE id = %s", (booking_id,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, "找不到該筆預約")

        if row["user_id"] != user["id"] and user.get("role") != "admin":
            raise HTTPException(403, "權限不足：只能取消自己的預約")

        if row["status"] not in ("pending", "approved"):
            raise HTTPException(400, "僅「待審核」或「已核准」的預約可以取消")

        cur.execute(
            "UPDATE bookings SET status = 'cancelled' WHERE id = %s",
            (booking_id,),
        )
        return {"id": booking_id, "status": "cancelled"}


# ---------------------------------------------------------------------------
# 管理操作 API（僅限空間管理員 admin）
# ---------------------------------------------------------------------------
@router.post("/api/bookings/{booking_id}/review")
def review_booking(booking_id: int, data: ReviewIn, request: Request):
    require_admin(request)
    status = "approved" if data.approved else "rejected"
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT room_id, booking_date, start_time, end_time, status FROM bookings WHERE id = %s",
            (booking_id,),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, "找不到該筆預約")
        if row["status"] != "pending":
            raise HTTPException(400, "僅可審核待審核（pending）狀態的申請")

        # 若有借教室且管理員要核准，再次確認該時段沒有被模組三的新排定課程佔用
        if data.approved and row["room_id"] is not None:
            check_course_conflict(row["room_id"], row["booking_date"], row["start_time"], row["end_time"])

        cur.execute(
            "UPDATE bookings SET status = %s, review_comment = %s WHERE id = %s",
            (status, data.comment, booking_id),
        )
        return {"id": booking_id, "status": status}


@router.post("/api/bookings/{booking_id}/{action}")
def handover(booking_id: int, action: str, request: Request):
    require_admin(request)
    if action not in ("borrow", "return"):
        raise HTTPException(400, "無效操作")

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT status FROM bookings WHERE id = %s", (booking_id,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, "找不到該筆預約")

        if action == "borrow" and row["status"] != "approved":
            raise HTTPException(400, "僅已核准（approved）的預約可註記借出")
        if action == "return" and row["status"] != "borrowed":
            raise HTTPException(400, "僅借出中（borrowed）的預約可確認歸還")

        status = "borrowed" if action == "borrow" else "returned"
        cur.execute("UPDATE bookings SET status = %s WHERE id = %s", (status, booking_id))
        return {"id": booking_id, "status": status}