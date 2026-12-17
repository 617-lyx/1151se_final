"""
模組二：空間與物品預約借用模組

功能
- 需登入後才能申請空間時段與教學器材借用（自動檢查時段重疊）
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


# ---------------------------------------------------------------------------
# 資料模型
# ---------------------------------------------------------------------------
class BookingIn(BaseModel):
    room_code: str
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
        cur.execute(
            """
            SELECT b.*, u.name AS user_name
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
        return cur.fetchall()


@router.post("/api/bookings")
def create_booking(data: BookingIn, request: Request):
    user = require_login(request)
    if data.end_time <= data.start_time:
        raise HTTPException(400, "結束時間要晚於開始時間")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM rooms WHERE room_code = %s", (data.room_code,))
        room = cur.fetchone()
        if not room:
            raise HTTPException(404, "找不到教室")

        # 檢查同一教室同一天是否與已核准或借出中的時段重疊
        cur.execute(
            """
            SELECT id FROM bookings
            WHERE room_id = %s
              AND booking_date = %s
              AND status IN ('approved', 'borrowed')
              AND NOT (end_time <= %s OR start_time >= %s)
            """,
            (room["id"], data.booking_date, data.start_time, data.end_time),
        )
        if cur.fetchone():
            raise HTTPException(409, "該時段已有核准或借出中的預約")

        cur.execute(
            """
            INSERT INTO bookings (room_id, user_id, booking_date, start_time, end_time)
            VALUES (%s, %s, %s, %s, %s) RETURNING id
            """,
            (room["id"], user["id"], data.booking_date, data.start_time, data.end_time),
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
        cur.execute(
            """
            SELECT b.*, r.room_code, u.name AS user_name,
                   COALESCE(array_agg(bi.item_name) FILTER (WHERE bi.item_name IS NOT NULL), '{}') AS items
            FROM bookings b
            JOIN rooms r ON b.room_id = r.id
            JOIN users u ON b.user_id = u.id
            LEFT JOIN booking_items bi ON b.id = bi.booking_id
            GROUP BY b.id, r.room_code, u.name
            ORDER BY b.id DESC
            """
        )
        return cur.fetchall()


@router.post("/api/bookings/{booking_id}/cancel")
def cancel_booking(booking_id: int, request: Request):
    user = require_login(request)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT user_id, status FROM bookings WHERE id = %s", (booking_id,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, "找不到該筆預約")

        # 僅本人或管理員可取消
        if row["user_id"] != user["id"] and user.get("role") != "admin":
            raise HTTPException(403, "權限不足：只能取消自己的預約")

        # 僅待審核或已核准（尚未借出）的預約可取消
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
        cur.execute("SELECT status FROM bookings WHERE id = %s", (booking_id,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, "找不到該筆預約")
        if row["status"] != "pending":
            raise HTTPException(400, "僅可審核待審核（pending）狀態的申請")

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