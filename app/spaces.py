"""
模組一：管院空間查詢模組

功能
- 不須登入即可查詢、瀏覽空間資訊（依大樓／樓層／類型／容量／關鍵字篩選）
- 管理員（session 中 role == 'admin'）可新增、修改、刪除空間資料
- 360 全景照片（存在共用 DB 的 room_panoramas 表，組員之間共用）
- 平面圖標示教室位置（rooms.map_x / rooms.map_y，管理員可在平面圖上點選調整）

資料表
- 沿用共用的 rooms 表，只「新增欄位」，不更動模組二使用的 id / room_code / name
- 啟動時由 ensure_schema() 自動補欄位與既有資料，可重複執行
"""
import io
import math
import os
import re
from pathlib import Path
from typing import Optional

import psycopg2
from psycopg2 import errors as pg_errors
from psycopg2.extras import RealDictCursor
from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

router = APIRouter()

BASE_DIR = Path(__file__).resolve().parent
TEMPLATE_DIR = BASE_DIR / "templates" if (BASE_DIR / "templates").exists() else BASE_DIR.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATE_DIR))
SAMPLE_PANORAMA = BASE_DIR / "static" / "spaces" / "sample_panorama.jpg"

# 平面圖座標系統（每一層樓都是 1000 x 600 的示意圖）
MAP_W, MAP_H = 1000, 600
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_PANORAMA_WIDTH = 4096  # 超過多數手機 WebGL 的貼圖上限會無法顯示，上傳時自動縮小


def get_conn():
    return psycopg2.connect(os.getenv("DATABASE_URL"), cursor_factory=RealDictCursor)


def require_admin(request: Request):
    user = request.session.get("user")
    if not user or user.get("role") != "admin":
        raise HTTPException(403, "僅管理員可以執行此操作")
    return user


# ---------------------------------------------------------------------------
# 資料表擴充與初始資料
# ---------------------------------------------------------------------------
SCHEMA_SQL = """
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS building    VARCHAR(30);
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS floor       VARCHAR(10);
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS room_type   VARCHAR(50);
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS capacity    INT;
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS equipment   TEXT;
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS description TEXT;
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS map_x       REAL;
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS map_y       REAL;

CREATE TABLE IF NOT EXISTS room_panoramas (
    room_id    INT PRIMARY KEY REFERENCES rooms(id) ON DELETE CASCADE,
    mime       VARCHAR(50) NOT NULL,
    image      BYTEA NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


def parse_room(room_code: str, name: str) -> dict:
    """從既有的 room_code / name 推算大樓、樓層、類型、容量。"""
    code = room_code.strip()
    building, floor = "其他", None
    m = re.match(r"^管(B?)(\d)", code)
    if m:
        building = "管理學院"
        floor = f"B{m.group(2)}" if m.group(1) else m.group(2)  # 管B15 → B1、管457 → 4
    m = re.match(r"^教([A-Z])(\d)", code)
    if m:
        building = f"教學大樓{m.group(1)}"
        floor = m.group(2)

    cap = re.search(r"(\d+)\s*人", name or "")
    room_type = re.sub(r"\(\s*\d+\s*人\s*\)", "", name or "").strip() or None
    return {
        "building": building,
        "floor": floor,
        "capacity": int(cap.group(1)) if cap else None,
        "room_type": room_type,
    }


def default_positions(codes: list) -> dict:
    """同一層樓的教室沿走廊兩側排列，回傳 {room_code: (x, y)}。"""
    codes = sorted(codes)
    top = codes[0::2]
    bottom = codes[1::2]
    pos = {}
    for row, y in ((top, 150), (bottom, 450)):
        n = max(len(row), 1)
        step = (MAP_W - 120) / n
        for i, c in enumerate(row):
            pos[c] = (round(60 + step * (i + 0.5), 1), y)
    return pos


def ensure_schema():
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(SCHEMA_SQL)

        # 補上尚未有大樓資訊的舊資料
        cur.execute("SELECT id, room_code, name FROM rooms WHERE building IS NULL")
        for r in cur.fetchall():
            p = parse_room(r["room_code"], r["name"])
            cur.execute(
                """UPDATE rooms SET building=%s, floor=%s, room_type=%s,
                       capacity=COALESCE(capacity, %s)
                   WHERE id=%s""",
                (p["building"], p["floor"], p["room_type"], p["capacity"], r["id"]),
            )

        # 補上尚未定位的平面圖座標
        cur.execute("SELECT DISTINCT building, floor FROM rooms WHERE map_x IS NULL")
        for g in cur.fetchall():
            cur.execute(
                "SELECT room_code FROM rooms WHERE building IS NOT DISTINCT FROM %s AND floor IS NOT DISTINCT FROM %s",
                (g["building"], g["floor"]),
            )
            codes = [r["room_code"] for r in cur.fetchall()]
            for code, (x, y) in default_positions(codes).items():
                cur.execute(
                    "UPDATE rooms SET map_x=%s, map_y=%s WHERE room_code=%s AND map_x IS NULL",
                    (x, y, code),
                )


# ---------------------------------------------------------------------------
# 頁面
# ---------------------------------------------------------------------------
@router.get("/spaces", response_class=HTMLResponse)
def spaces_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="spaces.html",
        context={"user": request.session.get("user")},
    )


@router.get("/spaces/sample-panorama.jpg")
def sample_panorama():
    return FileResponse(SAMPLE_PANORAMA, media_type="image/jpeg")


# ---------------------------------------------------------------------------
# 查詢 API（不須登入）
# ---------------------------------------------------------------------------
LIST_SQL = """
SELECT r.id, r.room_code, r.name, r.building, r.floor, r.room_type, r.capacity,
       r.equipment, r.description, r.map_x, r.map_y,
       (p.room_id IS NOT NULL) AS has_panorama
FROM rooms r
LEFT JOIN room_panoramas p ON p.room_id = r.id
"""


@router.get("/api/spaces")
def list_spaces(
    building: Optional[str] = None,
    floor: Optional[str] = None,
    room_type: Optional[str] = None,
    min_capacity: Optional[int] = None,
    q: Optional[str] = None,
):
    where, params = [], []
    if building:
        where.append("r.building = %s"); params.append(building)
    if floor:
        where.append("r.floor = %s"); params.append(floor)
    if room_type:
        where.append("r.room_type = %s"); params.append(room_type)
    if min_capacity:
        where.append("r.capacity >= %s"); params.append(min_capacity)
    if q:
        where.append("(r.room_code ILIKE %s OR r.name ILIKE %s OR r.equipment ILIKE %s OR r.description ILIKE %s)")
        params += [f"%{q.strip()}%"] * 4
    sql = LIST_SQL + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY (r.building <> '管理學院'), r.building, r.floor, r.room_code"
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


@router.get("/api/spaces/meta")
def spaces_meta():
    """篩選下拉選單用的選項。"""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT DISTINCT building FROM rooms WHERE building IS NOT NULL")
        buildings = sorted((r["building"] for r in cur.fetchall()), key=lambda b: (b != "管理學院", b))
        cur.execute("SELECT DISTINCT building, floor FROM rooms WHERE floor IS NOT NULL")
        floors = {}
        for r in cur.fetchall():
            floors.setdefault(r["building"], []).append(r["floor"])
        for b in floors:
            floors[b].sort(key=lambda f: (0, f) if f.startswith("B") else (1, f))
        cur.execute("SELECT DISTINCT room_type FROM rooms WHERE room_type IS NOT NULL ORDER BY room_type")
        types = [r["room_type"] for r in cur.fetchall()]
    return {"buildings": buildings, "floors": floors, "types": types, "map": {"w": MAP_W, "h": MAP_H}}


@router.get("/api/spaces/{room_id}")
def get_space(room_id: int):
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(LIST_SQL + " WHERE r.id = %s", (room_id,))
        row = cur.fetchone()
    if not row:
        raise HTTPException(404, "找不到該空間")
    return row


@router.get("/api/spaces/{room_id}/panorama")
def get_panorama(room_id: int):
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT mime, image FROM room_panoramas WHERE room_id = %s", (room_id,))
        row = cur.fetchone()
    if not row:
        raise HTTPException(404, "此空間尚未上傳全景照片")
    return Response(
        content=bytes(row["image"]),
        media_type=row["mime"],
        headers={"Cache-Control": "public, max-age=300"},
    )


# ---------------------------------------------------------------------------
# 管理 API（僅管理員）
# ---------------------------------------------------------------------------
class SpaceIn(BaseModel):
    room_code: str = Field(..., min_length=1, max_length=30)
    name: str = Field(..., min_length=1, max_length=100)
    building: Optional[str] = Field(None, max_length=30)
    floor: Optional[str] = Field(None, max_length=10)
    room_type: Optional[str] = Field(None, max_length=50)
    capacity: Optional[int] = Field(None, ge=0, le=5000)
    equipment: Optional[str] = None
    description: Optional[str] = None
    map_x: Optional[float] = Field(None, ge=0, le=MAP_W)
    map_y: Optional[float] = Field(None, ge=0, le=MAP_H)


def _clean(data: SpaceIn) -> dict:
    d = data.model_dump()
    for k, v in d.items():
        if isinstance(v, str):
            d[k] = v.strip() or None
    if not d["room_code"] or not d["name"]:
        raise HTTPException(400, "空間編號與名稱不可空白")
    return d


@router.post("/api/spaces")
def create_space(data: SpaceIn, request: Request):
    require_admin(request)
    d = _clean(data)
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """INSERT INTO rooms (room_code, name, building, floor, room_type, capacity,
                                      equipment, description, map_x, map_y)
                   VALUES (%(room_code)s, %(name)s, %(building)s, %(floor)s, %(room_type)s, %(capacity)s,
                           %(equipment)s, %(description)s, %(map_x)s, %(map_y)s)
                   RETURNING id""",
                d,
            )
            return {"id": cur.fetchone()["id"]}
    except pg_errors.UniqueViolation:
        raise HTTPException(409, f"空間編號「{d['room_code']}」已存在")


@router.put("/api/spaces/{room_id}")
def update_space(room_id: int, data: SpaceIn, request: Request):
    require_admin(request)
    d = _clean(data)
    d["id"] = room_id
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """UPDATE rooms SET room_code=%(room_code)s, name=%(name)s, building=%(building)s,
                       floor=%(floor)s, room_type=%(room_type)s, capacity=%(capacity)s,
                       equipment=%(equipment)s, description=%(description)s,
                       map_x=%(map_x)s, map_y=%(map_y)s
                   WHERE id=%(id)s RETURNING id""",
                d,
            )
            if not cur.fetchone():
                raise HTTPException(404, "找不到該空間")
            return {"id": room_id}
    except pg_errors.UniqueViolation:
        raise HTTPException(409, f"空間編號「{d['room_code']}」已存在")


@router.delete("/api/spaces/{room_id}")
def delete_space(room_id: int, request: Request):
    require_admin(request)
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM rooms WHERE id = %s RETURNING id", (room_id,))
            if not cur.fetchone():
                raise HTTPException(404, "找不到該空間")
            return {"deleted": room_id}
    except pg_errors.ForeignKeyViolation:
        raise HTTPException(409, "此空間已有預約借用紀錄（模組二），無法刪除")


@router.post("/api/spaces/{room_id}/panorama")
async def upload_panorama(room_id: int, request: Request, file: UploadFile = File(...)):
    require_admin(request)
    raw = await file.read()
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "檔案太大（上限 15MB）")
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(raw))
        img = img.convert("RGB")
    except Exception:
        raise HTTPException(400, "無法讀取圖片，請上傳 JPG 或 PNG")
    if img.width > MAX_PANORAMA_WIDTH:
        h = round(img.height * MAX_PANORAMA_WIDTH / img.width)
        img = img.resize((MAX_PANORAMA_WIDTH, h), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    data = buf.getvalue()

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM rooms WHERE id = %s", (room_id,))
        if not cur.fetchone():
            raise HTTPException(404, "找不到該空間")
        cur.execute(
            """INSERT INTO room_panoramas (room_id, mime, image) VALUES (%s, 'image/jpeg', %s)
               ON CONFLICT (room_id) DO UPDATE SET image = EXCLUDED.image, mime = EXCLUDED.mime, updated_at = now()""",
            (room_id, psycopg2.Binary(data)),
        )
    ratio = img.width / img.height
    warning = None if math.isclose(ratio, 2.0, rel_tol=0.08) else "提醒：360 全景照片的寬高比應為 2:1，這張照片可能會變形"
    return {"room_id": room_id, "width": img.width, "height": img.height, "warning": warning}


@router.delete("/api/spaces/{room_id}/panorama")
def delete_panorama(room_id: int, request: Request):
    require_admin(request)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM room_panoramas WHERE room_id = %s", (room_id,))
    return {"room_id": room_id, "deleted": True}
