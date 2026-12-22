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
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import psycopg2
from psycopg2 import errors as pg_errors
from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

try:
    from app.db import get_conn
except ImportError:
    from db import get_conn

router = APIRouter()

BASE_DIR = Path(__file__).resolve().parent
TEMPLATE_DIR = BASE_DIR / "templates" if (BASE_DIR / "templates").exists() else BASE_DIR.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATE_DIR))
SAMPLE_PANORAMA = BASE_DIR / "static" / "spaces" / "sample_panorama.jpg"   # 尚未上傳實景時的示範全景

# 平面圖
# - 管理學院各樓層使用管院官方樓層導覽圖（https://cm.ncnu.edu.tw/p/406-1066-39100,r1554.php）
#   座標單位＝官方圖片原始像素（7680 x 4320），map_x / map_y 為教室中心，map_w / map_h 為教室大小
# - 沒有官方圖的樓層才使用 1000 x 600 的示意圖
MAP_W, MAP_H = 1000, 600
PLAN_W, PLAN_H = 7680, 4320
PLAN_CROP = (213, 612, 5082, 3513)  # 只顯示圖片中的平面圖區域（x, y, 寬, 高），裁掉標題與圖例
PLAN_BASE = "https://cm.ncnu.edu.tw/var/file/66/1066/img/10/"
FLOOR_PLANS = {
    ("管理學院", "B1"): PLAN_BASE + "542966494.png",
    ("管理學院", "1"): PLAN_BASE + "726046947.png",
    ("管理學院", "2"): PLAN_BASE + "777272264.png",
    ("管理學院", "3"): PLAN_BASE + "510566206.png",
    ("管理學院", "4"): PLAN_BASE + "701063044.png",
}
# 各樓層建築物實際所在的 x 範圍：B1、1F 建築只在圖的右半邊，顯示時會裁掉左邊空白並置中
PLAN_CONTENT = {
    ("管理學院", "B1"): (2475, 5296),
    ("管理學院", "1"): (1357, 5296),
}
DEFAULT_ROOM_SIZE = (400, 320)  # 管理員在官方平面圖上新增教室時的預設大小

# 各教室在官方平面圖上的位置：(中心 x, 中心 y, 寬, 高)
OFFICIAL_POSITIONS = {
    "管B11": (5040, 1597, 415, 820),
    "管B15": (5040, 3129, 415, 500),
    "管112": (5040, 2182, 415, 319),
    "管113": (5040, 2528, 415, 319),
    "管115": (5040, 2869, 415, 330),
    "管260": (487, 1338, 442, 676),
    "管268": (1575, 1472, 1022, 942),
    "管255": (487, 2528, 442, 319),
    "管241": (1171, 3853, 671, 436),
    "管228": (3757, 3853, 468, 436),
    "管226": (4242, 3853, 468, 436),
    "管217": (5040, 3505, 415, 229),
    "管215": (5040, 3042, 415, 676),
    "管213": (5040, 2528, 415, 319),
    "管212": (5040, 2182, 415, 319),
    "管210": (5040, 1698, 415, 330),
    "管207": (4292, 1716, 335, 367),
    "管206": (3917, 1716, 383, 367),
    "管204": (3917, 2182, 383, 319),
    "管203": (4292, 2182, 335, 319),
    "管371": (1575, 1472, 1022, 942),
    "管352": (487, 2962, 442, 516),
    "管350": (487, 3513, 442, 213),
    "管331": (3827, 3853, 330, 436),
    "管329": (4172, 3853, 330, 436),
    "管328": (4518, 3853, 330, 436),
    "管320": (5040, 3513, 415, 213),
    "管316": (5040, 2435, 415, 133),
    "管312": (5040, 1698, 415, 330),
    "管305": (3858, 2182, 266, 319),
    "管457": (487, 2182, 442, 319),
    "管451": (487, 3513, 442, 213),
    "管443": (998, 3853, 325, 436),
    "管432": (3398, 3853, 144, 436),
    "管431": (3739, 3853, 506, 436),
    "管429": (4172, 3707, 330, 144),
    "管428": (4172, 3930, 330, 282),
    "管427": (4518, 3853, 330, 436),
    "管406": (4351, 1716, 218, 367),
    "管405": (4119, 1716, 224, 367),
}
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_PANORAMA_WIDTH = 4096  # 超過多數手機 WebGL 的貼圖上限會無法顯示，上傳時自動縮小


# 管院官網「教室空間」的實景照片（https://cm.ncnu.edu.tw/p/403-1066-1366-1.php）
# room_code: (官網頁面編號, [照片路徑])；照片直接從學校網站載入，與平面圖相同
PHOTO_BASE = "https://cm.ncnu.edu.tw/var/file/66/1066/pictures/"
PHOTO_PAGE = "https://cm.ncnu.edu.tw/p/406-1066-{page},r1366.php?Lang=zh-tw"
OFFICIAL_PHOTOS = {
    "管B11": (31715, [
        "711/m/mczh-tw1920x1080_large11247_47150506266.jpg",
        "711/m/mczh-tw1920x1080_large11248_882701006266.jpg",
        "711/m/mczh-tw1920x1080_large9278_924766158508.jpg",
        "711/m/mczh-tw1920x1080_large9292_329029897559.jpg",
        "711/m/mczh-tw1920x1080_large9293_971984397560.jpg",
        "711/m/mczh-tw1920x1080_large9294_302826597560.jpg",
    ]),
    "管B15": (31716, [
        "779/m/mczh-tw700x700_large9279_468934861973.jpg",
        "779/m/mczh-tw700x700_large9285_616011496670.jpg",
        "779/m/mczh-tw700x700_large9286_876066596670.jpg",
        "779/m/mczh-tw700x700_large9287_188167196670.jpg",
    ]),
    "管112": (31717, [
        "324/m/mczh-tw700x700_large9280_705941062113.jpg",
        "324/m/mczh-tw700x700_large9288_976611596779.jpg",
        "324/m/mczh-tw700x700_large9289_610427996779.jpg",
        "324/m/mczh-tw700x700_large9290_180242596779.jpg",
    ]),
    "管115": (31722, [
        "924/m/mczh-tw700x700_large9281_186602496195.jpg",
        "924/m/mczh-tw700x700_large9282_766450796196.jpg",
        "924/m/mczh-tw700x700_large9283_518807596196.jpg",
        "924/m/mczh-tw700x700_large9284_586734196196.jpg",
    ]),
    "管213": (31723, [
        "93/m/mczh-tw700x700_large9295_372750997698.jpg",
        "93/m/mczh-tw700x700_large9296_477438697698.jpg",
        "93/m/mczh-tw700x700_large9297_701561597698.jpg",
        "93/m/mczh-tw700x700_large9298_269705797698.jpg",
    ]),
    "管215": (32059, [
        "168/m/mczh-tw700x700_large9398_609797856720.jpg",
        "168/m/mczh-tw700x700_large9399_879123556721.jpg",
        "168/m/mczh-tw700x700_large9400_13303656721.jpg",
        "168/m/mczh-tw700x700_large9401_612451956721.jpg",
        "168/m/mczh-tw700x700_large9402_600302656721.jpg",
        "168/m/mczh-tw700x700_large9403_288500556721.jpg",
        "168/m/mczh-tw700x700_large9404_326750656721.jpg",
    ]),
    "管226": (32060, [
        "241/m/mczh-tw700x700_large9405_738193656931.jpg",
        "241/m/mczh-tw700x700_large9406_921381156931.jpg",
        "241/m/mczh-tw700x700_large9407_530459056931.jpg",
        "241/m/mczh-tw700x700_large9408_991230456931.jpg",
    ]),
    "管228": (32061, [
        "806/m/mczh-tw700x700_large9409_960589058189.jpg",
        "806/m/mczh-tw700x700_large9410_633705558189.jpg",
        "806/m/mczh-tw700x700_large9411_613317258189.jpg",
        "806/m/mczh-tw700x700_large9412_417170758189.jpg",
    ]),
    "管241": (32062, [
        "802/m/mczh-tw700x700_large9413_1822660694.jpg",
        "802/m/mczh-tw700x700_large9414_24635060694.jpg",
        "802/m/mczh-tw700x700_large9415_177105660694.jpg",
    ]),
    "管260": (32063, [
        "634/m/mczh-tw700x700_large9416_760983960844.jpg",
        "634/m/mczh-tw700x700_large9417_320867960844.jpg",
        "634/m/mczh-tw700x700_large9418_599045560844.jpg",
        "634/m/mczh-tw700x700_large9419_51987160845.jpg",
        "634/m/mczh-tw700x700_large9420_638006560845.jpg",
    ]),
    "管268": (32064, [
        "965/m/mczh-tw700x700_large9421_91193961010.jpg",
        "965/m/mczh-tw700x700_large9422_269912661011.jpg",
        "965/m/mczh-tw700x700_large9423_932644161011.jpg",
        "965/m/mczh-tw700x700_large9424_230805861011.jpg",
        "965/m/mczh-tw700x700_large9425_155008161011.jpg",
        "965/m/mczh-tw700x700_large9426_847140061011.jpg",
    ]),
    "管312": (32066, [
        "800/m/mczh-tw700x700_large9432_880830761811.jpg",
        "800/m/mczh-tw700x700_large9433_395847661811.jpg",
        "800/m/mczh-tw700x700_large9434_377554161811.jpg",
        "800/m/mczh-tw700x700_large9435_779694661812.jpg",
        "800/m/mczh-tw700x700_large9436_837484261812.jpg",
    ]),
    "管371": (32067, [
        "347/m/mczh-tw700x700_large9437_607455562255.jpg",
        "347/m/mczh-tw700x700_large9438_755342862255.jpg",
        "347/m/mczh-tw700x700_large9439_429627662255.jpg",
        "347/m/mczh-tw700x700_large9440_369410662255.jpg",
        "347/m/mczh-tw700x700_large9441_498965762255.jpg",
        "347/m/mczh-tw700x700_large9442_876238062255.jpg",
    ]),
    "管427": (32068, [
        "471/m/mczh-tw700x700_large9443_570950462363.jpg",
        "471/m/mczh-tw700x700_large9444_792584862364.jpg",
        "471/m/mczh-tw700x700_large9445_922714962364.jpg",
        "471/m/mczh-tw700x700_large9446_676634062364.jpg",
    ]),
    "管443": (32069, [
        "850/m/mczh-tw700x700_large9447_238593762621.jpg",
        "850/m/mczh-tw700x700_large9448_21735762621.jpg",
        "850/m/mczh-tw700x700_large9449_255406762621.jpg",
        "850/m/mczh-tw700x700_large9450_617665862621.jpg",
        "850/m/mczh-tw700x700_large9451_658361762621.jpg",
    ]),
    "管457": (32070, [
        "362/m/mczh-tw700x700_large9452_705377262732.jpg",
        "362/m/mczh-tw700x700_large9453_320808762732.jpg",
        "362/m/mczh-tw700x700_large9454_426146962733.jpg",
        "362/m/mczh-tw700x700_large9455_754542262733.jpg",
        "362/m/mczh-tw700x700_large9456_497220962733.jpg",
    ]),
    "管255": (32204, [
        "376/m/mczh-tw700x700_large9465_185289213333.jpg",
    ]),
    "管352": (32205, [
        "118/m/mczh-tw700x700_large9466_813178113484.jpg",
    ]),
}


def official_photos(room_code: str) -> dict:
    page, files = OFFICIAL_PHOTOS.get(room_code, (None, []))
    return {
        "photos": [PHOTO_BASE + f for f in files],
        "photo_page": PHOTO_PAGE.format(page=page) if page else None,
    }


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
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS map_w       REAL;
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS map_h       REAL;
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS bookable    BOOLEAN NOT NULL DEFAULT TRUE;   -- 是否開放借用
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS hidden      BOOLEAN NOT NULL DEFAULT FALSE;  -- 隱藏：不出現在列表、詳情與平面圖（僅管理員看得到）

-- 記錄已執行過的一次性資料調整，確保每個調整只會執行一次
CREATE TABLE IF NOT EXISTS spaces_migrations (
    name   VARCHAR(100) PRIMARY KEY,
    ran_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 借用「僅借物品」時不指定教室，room_id 必須允許為空（舊資料庫建表時是 NOT NULL）
ALTER TABLE bookings ALTER COLUMN room_id DROP NOT NULL;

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


def _run_once(cur, name: str) -> bool:
    """搶到執行權才回傳 True（多位組員同時啟動也只會有一人執行）。"""
    cur.execute(
        "INSERT INTO spaces_migrations (name) VALUES (%s) ON CONFLICT DO NOTHING RETURNING name",
        (name,),
    )
    return cur.fetchone() is not None


def migrate_20261217_official_plan(cur):
    """1. 只保留管院教室（刪除教學大樓等非管院空間，連同其預約紀錄）
    2. 名稱中的「國企系」統一改為「管院」
    3. 套用官方樓層導覽圖上的教室位置"""
    cur.execute("SELECT id FROM rooms WHERE room_code NOT LIKE '管%%'")
    ids = [r["id"] for r in cur.fetchall()]
    if ids:
        cur.execute("DELETE FROM bookings WHERE room_id = ANY(%s)", (ids,))  # booking_items 會連帶刪除
        cur.execute("DELETE FROM rooms WHERE id = ANY(%s)", (ids,))          # 模組三的志願會連帶刪除、排定教室改為空
    cur.execute(
        """UPDATE rooms SET name = replace(name, '國企系', '管院'),
                            room_type = replace(room_type, '國企系', '管院'),
                            equipment = replace(equipment, '國企系', '管院'),
                            description = replace(description, '國企系', '管院')
           WHERE name LIKE '%%國企系%%' OR room_type LIKE '%%國企系%%'
              OR equipment LIKE '%%國企系%%' OR description LIKE '%%國企系%%'"""
    )
    for code, (x, y, w, h) in OFFICIAL_POSITIONS.items():
        cur.execute(
            "UPDATE rooms SET map_x=%s, map_y=%s, map_w=%s, map_h=%s WHERE room_code=%s",
            (x, y, w, h, code),
        )


# 教室設備：管理員編輯時可直接勾選的常見項目
AMENITY_CHOICES = ["冷氣", "投影機", "投影布幕", "大型螢幕", "互動觸控螢幕", "白板", "黑板", "麥克風", "音響",
                   "講桌電腦", "視訊會議設備", "無線投影", "可移動桌椅", "插座", "Wi-Fi"]
# 依類型帶入的預設設備（只套用在尚未填寫設備的空間，之後由管理員逐間修正）
DEFAULT_AMENITIES = [
    ("個案階梯教室", "冷氣、投影機、投影布幕、麥克風、音響、講桌電腦、Wi-Fi"),
    ("個案教室", "冷氣、投影機、投影布幕、白板、麥克風、音響、Wi-Fi"),
    ("一般教室", "冷氣、投影機、投影布幕、白板、麥克風、Wi-Fi"),
    ("未來教室", "冷氣、互動觸控螢幕、無線投影、可移動桌椅、插座、Wi-Fi"),
    ("會議廳", "冷氣、投影機、投影布幕、麥克風、音響、講桌電腦、Wi-Fi"),
    ("會議室", "冷氣、大型螢幕、白板、視訊會議設備、Wi-Fi"),
    ("研討室", "冷氣、大型螢幕、白板、Wi-Fi"),
    ("研究室", "冷氣、白板、插座、Wi-Fi"),
]


# 辦公室類空間：不開放借用、也不對外顯示（管院辦公室／系辦〔原國企系辦〕、主任辦公室、學會辦公室）
HIDDEN_ROOMS = ("管428", "管429", "管431")


def migrate_20261222_hide_offices(cur):
    cur.execute("UPDATE rooms SET hidden = TRUE, bookable = FALSE WHERE room_code = ANY(%s)", (list(HIDDEN_ROOMS),))


def migrate_20261218_default_amenities(cur):
    """尚未填寫設備的空間，依類型帶入常見設備。"""
    cur.execute("SELECT id, room_type, name FROM rooms WHERE equipment IS NULL OR btrim(equipment) = ''")
    for r in cur.fetchall():
        text = f"{r['room_type'] or ''} {r['name'] or ''}"
        for key, value in DEFAULT_AMENITIES:
            if key in text:
                cur.execute("UPDATE rooms SET equipment = %s WHERE id = %s", (value, r["id"]))
                break


def migrate_20261218_remove_5f(cur):
    """系統不再提供 5 樓（教師研究室），刪除 5 樓空間（連同其預約紀錄）。"""
    cur.execute("SELECT id FROM rooms WHERE building = '管理學院' AND floor = '5'")
    ids = [r["id"] for r in cur.fetchall()]
    if ids:
        cur.execute("DELETE FROM bookings WHERE room_id = ANY(%s)", (ids,))
        cur.execute("DELETE FROM rooms WHERE id = ANY(%s)", (ids,))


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

        # 一次性資料調整
        if _run_once(cur, "20261217_official_plan"):
            migrate_20261217_official_plan(cur)
        if _run_once(cur, "20261218_remove_5f"):
            migrate_20261218_remove_5f(cur)
        if _run_once(cur, "20261218_default_amenities"):
            migrate_20261218_default_amenities(cur)
        if _run_once(cur, "20261222_hide_offices"):
            migrate_20261222_hide_offices(cur)

        # 補上尚未定位的平面圖座標（只限沒有官方平面圖的樓層，官方圖由管理員點選位置）
        cur.execute("SELECT DISTINCT building, floor FROM rooms WHERE map_x IS NULL")
        for g in cur.fetchall():
            if (g["building"], g["floor"]) in FLOOR_PLANS:
                continue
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


# ---------------------------------------------------------------------------
# 查詢 API（不須登入）
# ---------------------------------------------------------------------------
# 台灣時間（固定 UTC+8，不受資料庫或伺服器所在時區影響）
TW_TZ = timezone(timedelta(hours=8))

# 與模組二共用的 bookings 狀態
ACTIVE_STATUSES = ("approved", "borrowed")             # 確定會使用該空間
VISIBLE_STATUSES = ("pending", "approved", "borrowed", "returned")  # 顯示在借用時段表

# 模組三「已排定」的課程在某天是否有上課（單次課程或每週重複課程）
COURSE_ON_DAY = """
    c.status = 'assigned' AND c.assigned_room_id = r.id
    AND (c.course_date = %(today)s
         OR (c.repeat_weekly AND %(today)s BETWEEN c.course_date AND c.repeat_until
             AND (%(today)s - c.course_date) %% 7 = 0))
"""


# 這堂課在 {day} 那天是否單次停課（模組三）。停課時教室仍保留、不開放借用
COURSE_CANCELLED = "EXISTS (SELECT 1 FROM course_cancellations x WHERE x.course_id = c.id AND x.class_date = %(today)s)"


def build_list_sql(with_courses: bool) -> str:
    """空間列表＋目前狀態。使用中＝模組二已核准／借出中的借用，或模組三已排定的課程正在上課。
    單次停課的課程不算今日課程；停課時段教室仍保留，所以不算空閒，in_use_kind 為 'cancelled'。"""
    if with_courses:
        course_cols = f"""
       cur_c.end_time AS course_until, cur_c.course_name AS course_now, cur_c.off AS course_off,
       (SELECT count(*) FROM courses c WHERE {COURSE_ON_DAY} AND NOT {COURSE_CANCELLED}) AS today_courses,
       (SELECT min(c.start_time) FROM courses c WHERE {COURSE_ON_DAY} AND c.start_time > %(now)s) AS next_course,"""
        course_join = f"""
LEFT JOIN LATERAL (
    SELECT c.end_time, c.course_name, {COURSE_CANCELLED} AS off FROM courses c
    WHERE {COURSE_ON_DAY} AND c.start_time <= %(now)s AND c.end_time > %(now)s
    ORDER BY off, c.end_time DESC LIMIT 1
) cur_c ON true"""
    else:
        course_cols = """
       NULL::time AS course_until, NULL::text AS course_now, NULL::boolean AS course_off, 0 AS today_courses, NULL::time AS next_course,"""
        course_join = ""
    return f"""
SELECT * FROM (
SELECT r.id, r.room_code, r.name, r.building, r.floor, r.room_type, r.capacity,
       r.equipment, r.description, r.map_x, r.map_y, r.map_w, r.map_h, r.bookable, r.hidden,
       (p.room_id IS NOT NULL) AS has_panorama,
       cur_b.end_time AS booking_until,{course_cols}
       (SELECT count(*) FROM bookings b
         WHERE b.room_id = r.id AND b.booking_date = %(today)s
           AND b.status IN ('pending', 'approved', 'borrowed')) AS today_count,
       (SELECT min(b.start_time) FROM bookings b
         WHERE b.room_id = r.id AND b.booking_date = %(today)s
           AND b.status IN ('approved', 'borrowed') AND b.start_time > %(now)s) AS next_booking
FROM rooms r
LEFT JOIN room_panoramas p ON p.room_id = r.id
LEFT JOIN LATERAL (
    SELECT max(b.end_time) AS end_time FROM bookings b
    WHERE b.room_id = r.id AND b.booking_date = %(today)s
      AND b.status IN ('approved', 'borrowed')
      AND b.start_time <= %(now)s AND b.end_time > %(now)s
) cur_b ON true{course_join}
) r0
CROSS JOIN LATERAL (
    SELECT (r0.booking_until IS NOT NULL OR r0.course_until IS NOT NULL) AS in_use,
           GREATEST(r0.booking_until, r0.course_until) AS in_use_until,
           LEAST(r0.next_booking, r0.next_course) AS next_start,
           CASE WHEN r0.course_until IS NOT NULL AND NOT r0.course_off THEN 'course'
                WHEN r0.booking_until IS NOT NULL THEN 'booking'
                WHEN r0.course_until IS NOT NULL THEN 'cancelled' END AS in_use_kind
) st
"""


def courses_ready(cur) -> bool:
    """模組三的 courses 資料表存在才合併課程資料（避免模組一單獨啟動時出錯）。"""
    cur.execute("SELECT to_regclass('public.courses') IS NOT NULL AS ok")
    return cur.fetchone()["ok"]


def is_admin(request: Optional[Request]) -> bool:
    return bool(request) and (request.session.get("user") or {}).get("role") == "admin"


def now_params() -> dict:
    now = datetime.now(TW_TZ)
    return {"today": now.date(), "now": now.time().replace(microsecond=0)}


@router.get("/spaces/sample-panorama.jpg")
def sample_panorama():
    return FileResponse(SAMPLE_PANORAMA, media_type="image/jpeg")


@router.get("/api/spaces")
def list_spaces(
    request: Request = None,
    building: Optional[str] = None,
    floor: Optional[str] = None,
    room_type: Optional[str] = None,
    min_capacity: Optional[int] = None,
    q: Optional[str] = None,
    available_now: bool = False,
):
    where, params = [], now_params()
    if not is_admin(request):
        where.append("NOT r0.hidden")
    if building:
        where.append("r0.building = %(building)s"); params["building"] = building
    if floor:
        where.append("r0.floor = %(floor)s"); params["floor"] = floor
    if room_type:
        where.append("r0.room_type = %(room_type)s"); params["room_type"] = room_type
    if min_capacity:
        where.append("r0.capacity >= %(min_capacity)s"); params["min_capacity"] = min_capacity
    if q:
        # 只比對教室編號的開頭：「12」→ 管12x；「管1」「b1」也可以
        code = re.sub(r"^管", "", q.strip()).upper()
        where.append("upper(regexp_replace(r0.room_code, '^管', '')) LIKE %(q)s")
        params["q"] = code.replace("%", "").replace("_", "") + "%"
    if available_now:
        where.append("NOT st.in_use")
    with get_conn() as conn, conn.cursor() as cur:
        sql = build_list_sql(courses_ready(cur)) + (" WHERE " + " AND ".join(where) if where else "") \
            + " ORDER BY (r0.building <> '管理學院'), r0.building, r0.floor, r0.room_code"
        cur.execute(sql, params)
        rows = cur.fetchall()
        # 搜尋用：每間教室目前／之後排定的課程名稱與授課教師（讓使用者可用課名、老師找教室）
        course_words = {}
        if courses_ready(cur):
            cur.execute(
                """SELECT c.assigned_room_id AS room_id,
                          array_agg(DISTINCT c.course_name) || array_agg(DISTINCT u.name) AS words
                   FROM courses c JOIN users u ON u.id = c.teacher_id
                   WHERE c.status = 'assigned' AND c.assigned_room_id IS NOT NULL
                     AND COALESCE(c.repeat_until, c.course_date) >= %(today)s
                   GROUP BY c.assigned_room_id""",
                params,
            )
            course_words = {r["room_id"]: r["words"] for r in cur.fetchall()}
    for r in rows:
        r.update(official_photos(r["room_code"]))
        r["course_words"] = course_words.get(r["id"], [])
    return rows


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
        cur.execute("SELECT DISTINCT room_type FROM rooms WHERE room_type IS NOT NULL AND NOT hidden ORDER BY room_type")
        types = [r["room_type"] for r in cur.fetchall()]
    plans = {f"{b}|{f}": url for (b, f), url in FLOOR_PLANS.items()}
    content = {f"{b}|{f}": rng for (b, f), rng in PLAN_CONTENT.items()}
    return {
        "buildings": buildings, "floors": floors, "types": types, "amenities": AMENITY_CHOICES,
        "map": {"w": MAP_W, "h": MAP_H},
        "plan": {"w": PLAN_W, "h": PLAN_H, "crop": PLAN_CROP, "default_size": DEFAULT_ROOM_SIZE, "images": plans, "content": content},
    }


@router.get("/api/spaces/{room_id}")
def get_space(room_id: int, request: Request):
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(build_list_sql(courses_ready(cur)) + " WHERE r0.id = %(id)s", {**now_params(), "id": room_id})
        row = cur.fetchone()
    if not row or (row["hidden"] and not is_admin(request)):
        raise HTTPException(404, "找不到該空間")
    row.update(official_photos(row["room_code"]))
    return row


@router.get("/api/spaces/{room_id}/bookings")
def space_bookings(room_id: int, request: Request, week_start: Optional[date] = None):
    """某空間一週內的使用狀況：模組二的借用（bookings）＋模組三已排定的課程（courses）。
    訪客只看得到借用的時段與狀態；登入者才看得到申請人姓名。課程名稱與授課教師為公開資訊。"""
    today = datetime.now(TW_TZ).date()
    start = week_start or (today - timedelta(days=today.weekday()))
    start = start - timedelta(days=start.weekday())   # 一律對齊到週一
    end = start + timedelta(days=6)
    show_name = bool(request.session.get("user"))
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT hidden FROM rooms WHERE id = %s", (room_id,))
        room = cur.fetchone()
        if not room or (room["hidden"] and not is_admin(request)):
            raise HTTPException(404, "找不到該空間")
        cur.execute(
            """SELECT b.id, b.booking_date, b.start_time, b.end_time, b.status, u.name AS user_name,
                      COALESCE(array_agg(bi.item_name || CASE WHEN COALESCE(bi.quantity, 1) > 1 THEN ' ×' || bi.quantity ELSE '' END) FILTER (WHERE bi.item_name IS NOT NULL), '{}') AS items
               FROM bookings b
               JOIN users u ON u.id = b.user_id
               LEFT JOIN booking_items bi ON bi.booking_id = b.id
               WHERE b.room_id = %s AND b.booking_date BETWEEN %s AND %s
                 AND b.status IN %s
               GROUP BY b.id, u.name
               ORDER BY b.booking_date, b.start_time""",
            (room_id, start, end, VISIBLE_STATUSES),
        )
        rows = cur.fetchall()
        courses = []
        if courses_ready(cur):
            cur.execute(
                """SELECT c.id, c.course_name, c.course_date, c.repeat_weekly, c.repeat_until,
                          c.start_time, c.end_time, u.name AS teacher_name
                   FROM courses c JOIN users u ON u.id = c.teacher_id
                   WHERE c.status = 'assigned' AND c.assigned_room_id = %s
                     AND c.course_date <= %s AND COALESCE(c.repeat_until, c.course_date) >= %s""",
                (room_id, end, start),
            )
            found = cur.fetchall()
            cur.execute("SELECT course_id, class_date FROM course_cancellations WHERE class_date BETWEEN %s AND %s", (start, end))
            off = {(x["course_id"], x["class_date"]) for x in cur.fetchall()}
            for c in found:
                d = c["course_date"]
                if c["repeat_weekly"] and d < start:       # 跳到本週第一次上課的日期
                    d = d + timedelta(days=((start - d).days + 6) // 7 * 7)
                last = c["repeat_until"] if c["repeat_weekly"] else c["course_date"]
                while d <= min(end, last):
                    courses.append({"id": c["id"], "booking_date": d, "start_time": c["start_time"],
                                    "end_time": c["end_time"], "status": "course", "cancelled": (c["id"], d) in off,
                                    "course_name": c["course_name"], "user_name": c["teacher_name"], "items": []})
                    if not c["repeat_weekly"]:
                        break
                    d += timedelta(days=7)
    if not show_name:
        for r in rows:
            r["user_name"] = None
    merged = sorted(rows + courses, key=lambda x: (x["booking_date"], x["start_time"]))
    return {"week_start": start, "week_end": end, "today": today, "bookings": merged}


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
    map_x: Optional[float] = Field(None, ge=0, le=PLAN_W)
    map_y: Optional[float] = Field(None, ge=0, le=PLAN_H)
    map_w: Optional[float] = Field(None, ge=0, le=PLAN_W)
    map_h: Optional[float] = Field(None, ge=0, le=PLAN_H)
    bookable: bool = True
    hidden: bool = False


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
                                      equipment, description, map_x, map_y, map_w, map_h, bookable, hidden)
                   VALUES (%(room_code)s, %(name)s, %(building)s, %(floor)s, %(room_type)s, %(capacity)s,
                           %(equipment)s, %(description)s, %(map_x)s, %(map_y)s, %(map_w)s, %(map_h)s,
                           %(bookable)s, %(hidden)s)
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
                       map_x=%(map_x)s, map_y=%(map_y)s, map_w=%(map_w)s, map_h=%(map_h)s,
                       bookable=%(bookable)s, hidden=%(hidden)s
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
        raise HTTPException(409, "此空間已有預約借用紀錄，無法刪除")


@router.post("/api/spaces/{room_id}/panorama")
async def upload_panorama(room_id: int, request: Request, file: UploadFile = File(...)):
    require_admin(request)
    raw = await file.read()
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "檔案太大（上限 5MB），請先壓縮圖片或降低解析度後再上傳")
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
