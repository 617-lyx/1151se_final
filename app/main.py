import os
import secrets
from pathlib import Path
import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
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

app.add_middleware(SessionMiddleware, secret_key=SESSION_SECRET_KEY)

# 自動偵測 templates 資料夾位置（支援放在 app/ 內或專案最外層）
BASE_DIR = Path(__file__).resolve().parent
TEMPLATE_DIR = BASE_DIR / "templates" if (BASE_DIR / "templates").exists() else BASE_DIR.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATE_DIR))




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


# 註冊、登入、登出、帳號審核：見 app/auth.py（三個模組共用）
try:
    from app import auth as auth_module
except ImportError:
    import auth as auth_module

app.include_router(auth_module.router)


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
def init_schedule_module():
    # 建立模組三的 courses / course_preferences 資料表（CREATE TABLE IF NOT EXISTS，可重複執行）
    try:
        schedule_module.ensure_schema()
    except Exception as e:
        print(f"[模組三] 資料表初始化失敗：{e}")