import os
import secrets
from pathlib import Path
import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

# 自動讀取專案根目錄的 .env 檔案
load_dotenv()

DB_URL = os.getenv("DATABASE_URL")
if not DB_URL:
    raise RuntimeError("找不到 DATABASE_URL，請確認專案根目錄已建立 .env 檔案")

app = FastAPI(title="管院空間與教學資源整合系統")

# 啟用 Session（讓登入狀態可以跨首頁與三個模組共享）
# 金鑰從 .env 的 SESSION_SECRET_KEY 讀取，不寫在程式碼裡（否則任何人都能偽造登入狀態）。
# 沒有設定時改用每次啟動隨機產生的金鑰：網站照常運作，只是伺服器重開後所有人要重新登入。
SESSION_SECRET_KEY = os.getenv("SESSION_SECRET_KEY", "").strip()
if not SESSION_SECRET_KEY:
    SESSION_SECRET_KEY = secrets.token_hex(32)
    print("[提醒] .env 沒有設定 SESSION_SECRET_KEY，已改用臨時金鑰（伺服器重開後需重新登入）。")
    print('       產生方式：py -c "import secrets; print(secrets.token_hex(32))"，把結果填進 .env')

# 登入狀態 8 小時後失效；SameSite=Lax 可防止其他網站帶著登入狀態偷送表單（CSRF）
app.add_middleware(SessionMiddleware, secret_key=SESSION_SECRET_KEY, max_age=8 * 60 * 60, same_site="lax")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """基本安全標頭：禁止被其他網站嵌入、禁止瀏覽器猜測檔案類型、不外洩完整來源網址。"""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response

# 自動偵測 templates 資料夾位置（支援放在 app/ 內或專案最外層）
BASE_DIR = Path(__file__).resolve().parent
TEMPLATE_DIR = BASE_DIR / "templates" if (BASE_DIR / "templates").exists() else BASE_DIR.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATE_DIR))

# 全站共用的 CSS、JS、圖示
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


# ---------------------------------------------------------------------------
# 錯誤處理：網頁顯示友善的錯誤頁，API 回傳 JSON（前端統一顯示中文訊息）
# ---------------------------------------------------------------------------
ERROR_TEXT = {
    400: ("請求有誤", "送出的資料格式不正確，請確認後再試一次。"),
    401: ("請先登入", "這個頁面需要登入後才能使用。"),
    403: ("沒有權限", "你的帳號沒有使用這個功能的權限。如果你認為這是錯誤，請聯絡管理員。"),
    404: ("找不到頁面", "你要找的頁面不存在，可能是網址打錯了，或頁面已經移除。"),
    405: ("操作方式不正確", "這個網址不支援此操作方式。"),
    500: ("系統發生錯誤", "系統暫時發生問題，我們已記錄下來。請稍後再試，或回首頁重新操作。"),
    503: ("資料庫暫時無法連線", "系統暫時連不上資料庫，可能是網路不穩。請確認網路連線後重新整理頁面。"),
}


def wants_json(request: Request) -> bool:
    return request.url.path.startswith("/api/") or "application/json" in request.headers.get("accept", "")


def error_response(request: Request, code: int, detail=None):
    title, message = ERROR_TEXT.get(code, ERROR_TEXT[500] if code >= 500 else ERROR_TEXT[400])
    if detail in ("Not Found", "Method Not Allowed", "Unauthorized", "Forbidden", "Bad Request"):
        detail = None   # Starlette 預設的英文訊息改用中文
    if wants_json(request):
        return JSONResponse({"detail": detail or title}, status_code=code)
    if isinstance(detail, str) and detail and code < 500:
        message = detail
    return templates.TemplateResponse(
        request=request, name="error.html", status_code=code,
        context={"user": request.session.get("user"), "code": code, "title": title, "message": message},
    )


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    return error_response(request, exc.status_code, exc.detail)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    if wants_json(request):
        return JSONResponse({"detail": "輸入資料格式不正確，請檢查後再送出", "errors": jsonable_errors(exc)}, status_code=422)
    return error_response(request, 400)


def jsonable_errors(exc: RequestValidationError):
    return [{"loc": [str(x) for x in e.get("loc", [])], "msg": str(e.get("msg", ""))} for e in exc.errors()]


@app.exception_handler(psycopg2.OperationalError)
async def db_down(request: Request, exc: psycopg2.OperationalError):
    print(f"[資料庫] 連線失敗：{exc}")
    return error_response(request, 503, ERROR_TEXT[503][1])


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception):
    print(f"[錯誤] {request.method} {request.url.path}：{exc!r}")
    return error_response(request, 500)


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"ok": True}




# ---------------------------------------------------------------------------
# 系統總首頁與全域登入／登出
# ---------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    current_user = request.session.get("user")
    pending = 0
    if current_user and current_user.get("role") == "admin":
        try:
            pending = auth_module.pending_count()
        except Exception:
            pending = 0
    return templates.TemplateResponse(
        request=request,
        name="home.html",
        context={"user": current_user, "pending_count": pending}
    )


@app.get("/api/home/summary")
def home_summary(request: Request):
    """首頁儀表板：空間即時狀態、今日課程，以及登入者相關的待辦數字。"""
    user = request.session.get("user")
    rooms = spaces_module.list_spaces()
    data = {
        "rooms": len(rooms),
        "in_use": sum(1 for r in rooms if r["in_use"]),
        "courses_today": sum(int(r.get("today_courses") or 0) for r in rooms),
        "bookings_today": sum(int(r.get("today_count") or 0) for r in rooms),
    }
    if user:
        with spaces_module.get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """SELECT count(*) FILTER (WHERE status = 'pending') AS pending,
                          count(*) FILTER (WHERE status IN ('approved', 'borrowed') AND booking_date >= %s) AS upcoming
                   FROM bookings WHERE user_id = %s""",
                (spaces_module.now_params()["today"], user["id"]),
            )
            data["mine"] = cur.fetchone()
            data["mine"]["overdue"] = booking_module.find_overdue(cur, user["id"])
            if user.get("role") == "admin":
                cur.execute("SELECT count(*) AS n FROM bookings WHERE status = 'pending'")
                data["pending_bookings"] = cur.fetchone()["n"]
                cur.execute("SELECT count(*) AS n FROM bookings WHERE status = 'borrowed'")
                data["borrowed"] = cur.fetchone()["n"]
                data["overdue"] = len(booking_module.find_overdue(cur))
        if user.get("role") == "admin":
            data["pending_accounts"] = auth_module.pending_count()      # 等上面的連線還回來再查，不必多開一條
    return data


# 註冊、登入、登出、帳號審核：見 app/auth.py（三個模組共用）
try:
    from app import auth as auth_module, db as db_module
except ImportError:
    import auth as auth_module, db as db_module

app.include_router(auth_module.router)


@app.on_event("shutdown")
def close_db():
    db_module.close_idle()


@app.on_event("startup")
def init_auth_module():
    try:
        auth_module.ensure_schema()
    except Exception as e:
        print(f"[帳號] 資料表初始化失敗：{e}")


# ---------------------------------------------------------------------------
# 掛載各功能模組路由
# ---------------------------------------------------------------------------
# ===== 模組一：管院空間查詢 =====
try:
    from app import spaces as spaces_module   # 在專案根目錄執行 uvicorn app.main:app
except ImportError:
    import spaces as spaces_module            # 在 app/ 資料夾內執行 uvicorn main:app

app.include_router(spaces_module.router)


# ===== 模組二：空間與物品預約借用 =====
try:
    from app import booking as booking_module
except ImportError:
    import booking as booking_module

app.include_router(booking_module.router)


# ===== 模組三：志願排課 =====
try:
    from app import schedule as schedule_module
except ImportError:
    import schedule as schedule_module

app.include_router(schedule_module.router)


@app.on_event("startup")
def init_spaces_module():
    # 自動替 rooms 表補上模組一需要的欄位（可重複執行，不影響既有資料）
    try:
        spaces_module.ensure_schema()
    except Exception as e:
        print(f"[模組一] 資料表初始化失敗：{e}")


@app.on_event("startup")
def init_booking_module():
    # 器材庫存表與借用數量欄位（模組二）；需在模組一之後執行（bookings 欄位調整）
    try:
        booking_module.ensure_schema()
    except Exception as e:
        print(f"[模組二] 資料表初始化失敗：{e}")


@app.on_event("startup")
def init_schedule_module():
    # 建立模組三的 courses / course_preferences 資料表（CREATE TABLE IF NOT EXISTS，可重複執行）
    try:
        schedule_module.ensure_schema()
    except Exception as e:
        print(f"[模組三] 資料表初始化失敗：{e}")