import os
from pathlib import Path
from datetime import date, time, timedelta
from typing import List, Optional
import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

# 自動讀取專案根目錄的 .env 檔案
load_dotenv()

DB_URL = os.getenv("DATABASE_URL")
if not DB_URL:
    raise RuntimeError("找不到 DATABASE_URL，請確認專案根目錄已建立 .env 檔案")

app = FastAPI(title="管院空間/物品預約借用模組")

# 自動偵測 templates 資料夾位置（支援放在 app/ 內或專案最外層）
BASE_DIR = Path(__file__).resolve().parent
TEMPLATE_DIR = BASE_DIR / "templates" if (BASE_DIR / "templates").exists() else BASE_DIR.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATE_DIR))


def get_conn():
    return psycopg2.connect(DB_URL, cursor_factory=RealDictCursor)


class BookingIn(BaseModel):
    room_code: str
    user_id: int
    booking_date: date
    start_time: time
    end_time: time
    items: List[str] = []


class ReviewIn(BaseModel):
    approved: bool
    comment: str = ""


# 1. 系統總首頁（入口導覽頁）
@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    return templates.TemplateResponse(request=request, name="home.html")

# 2. 模組二：空間與物品預約借用頁面
@app.get("/booking", response_class=HTMLResponse)
def booking_page(request: Request):
    return templates.TemplateResponse(request=request, name="booking.html")

# 3. 預留給隊友整合的頁面路由（等組員合并程式碼時放進來）
# @app.get("/spaces", response_class=HTMLResponse)
# def spaces_page(request: Request):
#     return templates.TemplateResponse(request=request, name="spaces.html")
#
# @app.get("/schedule", response_class=HTMLResponse)
# def schedule_page(request: Request):
#     return templates.TemplateResponse(request=request, name="schedule.html")


@app.get("/api/rooms")
def get_rooms():
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM rooms ORDER BY room_code")
        return cur.fetchall()


@app.get("/api/week")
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
            WHERE r.room_code = %s AND b.booking_date BETWEEN %s AND %s AND b.status != 'rejected'
            ORDER BY b.booking_date, b.start_time
            """,
            (room_code, start, end),
        )
        return cur.fetchall()


@app.post("/api/bookings")
def create_booking(data: BookingIn):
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
            (room["id"], data.user_id, data.booking_date, data.start_time, data.end_time),
        )
        booking_id = cur.fetchone()["id"]
        for item in data.items:
            cur.execute(
                "INSERT INTO booking_items (booking_id, item_name) VALUES (%s, %s)",
                (booking_id, item),
            )
        return {"id": booking_id, "status": "pending"}


@app.post("/api/bookings/{booking_id}/review")
def review_booking(booking_id: int, data: ReviewIn):
    status = "approved" if data.approved else "rejected"
    with get_conn() as conn, conn.cursor() as cur:
        # 防呆：僅允許審核 pending 狀態的預約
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


@app.post("/api/bookings/{booking_id}/{action}")
def handover(booking_id: int, action: str):
    if action not in ("borrow", "return"):
        raise HTTPException(400, "無效操作")

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT status FROM bookings WHERE id = %s", (booking_id,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, "找不到該筆預約")

        # 防呆：確認狀態順序正確（approved -> borrowed -> returned）
        if action == "borrow" and row["status"] != "approved":
            raise HTTPException(400, "僅已核准（approved）的預約可註記借出")
        if action == "return" and row["status"] != "borrowed":
            raise HTTPException(400, "僅借出中（borrowed）的預約可確認歸還")

        status = "borrowed" if action == "borrow" else "returned"
        cur.execute("UPDATE bookings SET status = %s WHERE id = %s", (status, booking_id))
        return {"id": booking_id, "status": status}


@app.get("/api/bookings")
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