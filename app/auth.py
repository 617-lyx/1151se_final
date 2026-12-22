"""
共用功能：帳號註冊、審核、登入、登出（三個模組共用同一份 users 資料與 session）

- 註冊：填寫帳號（學號／教職員編號）、姓名、Email、密碼、身分（學生或教師），送出後為「待審核」
- 審核：管理員核准或退件（可加註審核意見），也可調整身分、重設密碼、停用帳號
- 登入：帳號＋密碼＋圖形驗證碼，只有「已核准」的帳號可以登入
- 登入後 session["user"] = {"id", "name", "role", "username"}，與各模組原本使用的格式相同

密碼使用 PBKDF2-SHA256（Python 內建 hashlib）加鹽雜湊後儲存，資料庫中不存明碼。
"""
import base64
import hashlib
import hmac
import io
import os
import random
import re
import secrets
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Optional
from urllib.parse import quote

import psycopg2
from psycopg2 import errors as pg_errors
from psycopg2.extras import RealDictCursor
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from PIL import Image, ImageDraw, ImageFont

router = APIRouter()

BASE_DIR = Path(__file__).resolve().parent
TEMPLATE_DIR = BASE_DIR / "templates" if (BASE_DIR / "templates").exists() else BASE_DIR.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATE_DIR))

ROLE_TEXT = {"user": "學生 / 一般使用者", "teacher": "教師", "admin": "空間管理員"}
STATUS_TEXT = {"pending": "待審核", "approved": "已核准", "rejected": "已退件", "disabled": "已停用"}
SELF_REGISTER_ROLES = ("user", "teacher")   # 管理員身分只能由管理員指派

# 預設管理員帳號：只在資料庫裡還沒有 admin 帳號時建立一次，已存在的 admin 不會被覆蓋。
# 密碼從 .env 的 DEFAULT_ADMIN_PASSWORD 讀取；沒有設定就隨機產生，並在終端機印出一次。
DEFAULT_ADMIN = {"username": "admin", "name": "系統管理員"}

# 登入失敗次數限制：同一個帳號或同一個 IP 在 10 分鐘內錯 5 次，鎖 5 分鐘（防止暴力猜密碼）
LOGIN_MAX_FAILS = 5
LOGIN_WINDOW = 10 * 60
LOGIN_LOCK = 5 * 60
_login_fails: dict = {}   # key -> [失敗時間戳記...]


def _throttle_keys(request: Request, username: str):
    ip = request.client.host if request.client else "?"
    return [f"u:{username.lower()}", f"ip:{ip}"]


def _locked_seconds(keys) -> int:
    now = time.time()
    wait = 0
    for k in keys:
        fails = [t for t in _login_fails.get(k, []) if now - t < LOGIN_WINDOW]
        _login_fails[k] = fails
        if len(fails) >= LOGIN_MAX_FAILS:
            wait = max(wait, int(LOGIN_LOCK - (now - fails[-1])))
    return max(wait, 0)


def _record_fail(keys):
    now = time.time()
    for k in keys:
        _login_fails.setdefault(k, []).append(now)


def _clear_fails(keys):
    for k in keys:
        _login_fails.pop(k, None)


# ---------------------------------------------------------------------------
# 圖形驗證碼：答案只留在伺服器記憶體，網頁只拿到隨機編號與圖片。
# 每張圖只能送出一次（不論對錯）、5 分鐘後過期；伺服器重開後舊的圖會失效，重新輸入即可。
# ---------------------------------------------------------------------------
CAPTCHA_CHARS = "ABCDEFGHJKMNPQRTUVWXY346789"   # 不含容易看錯的 0/O、1/I/L、2/Z、5/S
CAPTCHA_LENGTH = 4
CAPTCHA_TTL = 5 * 60
CAPTCHA_MAX = 2000                              # 最多同時保留幾張，避免被大量索取塞滿記憶體
_captchas: dict = {}                            # 編號 -> (答案, 到期時間)，依產生先後排列


def _draw_captcha(text: str) -> str:
    """畫出驗證碼圖片，回傳可直接放進 <img src> 的 data URI。"""
    w, h = 160, 52
    img = Image.new("RGB", (w, h), (247, 244, 236))
    draw = ImageDraw.Draw(img)

    def color(lo, hi):
        return tuple(random.randint(lo, hi) for _ in range(3))

    for _ in range(180):
        draw.point((random.randrange(w), random.randrange(h)), fill=color(120, 200))
    step = (w - 16) // len(text)
    for i, ch in enumerate(text):
        glyph = Image.new("RGBA", (46, 46), (0, 0, 0, 0))
        ImageDraw.Draw(glyph).text((23, 23), ch, font=ImageFont.load_default(size=random.randint(30, 35)),
                                   fill=color(20, 95) + (255,), anchor="mm")
        glyph = glyph.rotate(random.randint(-24, 24), resample=Image.Resampling.BICUBIC)
        img.paste(glyph, (8 + i * step + (step - 46) // 2, random.randint(0, h - 46)), glyph)
    for _ in range(3):
        draw.line([(0, random.randrange(h)), (w // 2, random.randrange(h)), (w, random.randrange(h))],
                  fill=color(90, 160), width=1)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def new_captcha() -> dict:
    now = time.time()
    for k in [k for k, (_, exp) in list(_captchas.items()) if exp < now]:
        _captchas.pop(k, None)
    while len(_captchas) >= CAPTCHA_MAX:
        _captchas.pop(next(iter(_captchas)), None)
    text = "".join(secrets.choice(CAPTCHA_CHARS) for _ in range(CAPTCHA_LENGTH))
    captcha_id = secrets.token_urlsafe(16)
    _captchas[captcha_id] = (text, now + CAPTCHA_TTL)
    return {"id": captcha_id, "image": _draw_captcha(text)}


def check_captcha(captcha_id: str, answer: str) -> Optional[str]:
    """驗證碼正確回傳 None，否則回傳錯誤訊息；取出後立即作廢，不能重複使用。"""
    text, exp = _captchas.pop(captcha_id, ("", 0))
    if not text or exp < time.time():
        return "驗證碼已過期，請輸入新的驗證碼"
    if not hmac.compare_digest(text.encode(), answer.strip().upper().encode()):
        return "驗證碼錯誤，請重新輸入"
    return None


USERNAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{3,30}$")
PBKDF2_ROUNDS = 200_000


@contextmanager
def get_conn():
    """取得資料庫連線：區塊正常結束就 commit、發生例外就 rollback，最後一定關閉連線。
    用法不變：with get_conn() as conn, conn.cursor() as cur: ..."""
    conn = psycopg2.connect(os.getenv("DATABASE_URL"), cursor_factory=RealDictCursor)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 密碼雜湊
# ---------------------------------------------------------------------------
def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), PBKDF2_ROUNDS).hex()
    return f"pbkdf2_sha256${PBKDF2_ROUNDS}${salt}${digest}"


def verify_password(password: str, stored: Optional[str]) -> bool:
    if not stored:
        return False
    try:
        _, rounds, salt, digest = stored.split("$")
        test = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(rounds)).hex()
        return hmac.compare_digest(test, digest)
    except Exception:
        return False


def check_password_rule(password: str) -> Optional[str]:
    if len(password) < 8:
        return "密碼至少需要 8 個字元"
    if not (re.search(r"[A-Za-z]", password) and re.search(r"\d", password)):
        return "密碼需同時包含英文字母與數字"
    return None


# ---------------------------------------------------------------------------
# 資料表擴充（沿用原本的 users 表，只新增欄位）
# ---------------------------------------------------------------------------
SCHEMA_SQL = """
ALTER TABLE users ADD COLUMN IF NOT EXISTS username      VARCHAR(30);
ALTER TABLE users ADD COLUMN IF NOT EXISTS password_hash TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS email         VARCHAR(120);
ALTER TABLE users ADD COLUMN IF NOT EXISTS status        VARCHAR(20) NOT NULL DEFAULT 'approved';
ALTER TABLE users ADD COLUMN IF NOT EXISTS review_note   TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS reviewed_at   TIMESTAMPTZ;
ALTER TABLE users ADD COLUMN IF NOT EXISTS created_at    TIMESTAMPTZ NOT NULL DEFAULT now();
"""


def ensure_schema():
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(SCHEMA_SQL)
        # 舊資料（以前只輸入姓名登入）沒有帳號：以 u<id> 當帳號，之後由管理員重設密碼才能登入
        cur.execute("UPDATE users SET username = 'u' || id WHERE username IS NULL")
        cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS users_username_key ON users (lower(username))")
        cur.execute("SELECT 1 FROM users WHERE lower(username) = %s", (DEFAULT_ADMIN["username"],))
        if not cur.fetchone():
            name = DEFAULT_ADMIN["name"]
            cur.execute("SELECT 1 FROM users WHERE name = %s", (name,))
            if cur.fetchone():
                name = name + "（admin）"
            password = os.getenv("DEFAULT_ADMIN_PASSWORD", "").strip()
            generated = not password
            if generated:
                password = "Admin" + secrets.token_hex(4)   # 例如 Admin3fa91c2b，符合密碼規則
            cur.execute(
                """INSERT INTO users (username, name, role, status, password_hash)
                   VALUES (%s, %s, 'admin', 'approved', %s)""",
                (DEFAULT_ADMIN["username"], name, hash_password(password)),
            )
            if generated:
                print("=" * 60)
                print(f"[帳號] 已建立預設管理員：帳號 admin，密碼 {password}")
                print("       這組密碼只會顯示這一次，請登入後到「我的帳號」修改密碼。")
                print("       （若想自訂，可在 .env 設定 DEFAULT_ADMIN_PASSWORD 後再首次啟動）")
                print("=" * 60)


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------
def safe_next(next_url: Optional[str]) -> str:
    """只允許站內網址，避免登入後被導向外部網站。"""
    if next_url and next_url.startswith("/") and not next_url.startswith("//"):
        return next_url
    return "/"


def current_user(request: Request):
    return request.session.get("user")


def require_admin_page(request: Request):
    user = current_user(request)
    if not user or user.get("role") != "admin":
        raise HTTPException(403, "僅管理員可以使用此功能")
    return user


def render(request: Request, name: str, **ctx):
    ctx.setdefault("user", current_user(request))
    ctx.setdefault("role_text", ROLE_TEXT)
    ctx.setdefault("status_text", STATUS_TEXT)
    return templates.TemplateResponse(request=request, name=name, context=ctx)


def pending_count() -> int:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM users WHERE status = 'pending'")
        return cur.fetchone()["n"]


# ---------------------------------------------------------------------------
# 登入／登出
# ---------------------------------------------------------------------------
@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/", msg: str = ""):
    if current_user(request):
        return RedirectResponse(safe_next(next), status_code=303)
    return render_login(request, next, msg=msg)


def render_login(request: Request, next: str, msg: str = "", error: str = "", username: str = ""):
    """顯示登入頁；每次都換一張新的驗證碼。"""
    resp = render(request, "login.html", next=safe_next(next), msg=msg, error=error, username=username,
                  captcha=new_captcha())
    resp.headers["Cache-Control"] = "no-store"
    return resp


@router.get("/api/captcha")
def api_captcha():
    """登入頁「換一張」用。"""
    return new_captcha()


@router.post("/login")
def login(request: Request, username: str = Form(...), password: str = Form(...), next: str = Form("/"),
          captcha_id: str = Form(""), captcha: str = Form("")):
    username = username.strip()
    keys = _throttle_keys(request, username)
    wait = _locked_seconds(keys)
    if wait > 0:
        return render_login(request, next, username=username,
                            error=f"登入失敗次數過多，請 {max(1, (wait + 59) // 60)} 分鐘後再試")
    # 先檢查驗證碼再查密碼；驗證碼打錯不計入登入失敗次數
    captcha_error = check_captcha(captcha_id, captcha)
    if captcha_error:
        return render_login(request, next, error=captcha_error, username=username)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, username, name, role, status, password_hash, review_note FROM users WHERE lower(username) = lower(%s)",
            (username,),
        )
        u = cur.fetchone()

    def fail(msg):
        return render_login(request, next, error=msg, username=username)

    if not u or not verify_password(password, u["password_hash"]):
        _record_fail(keys)
        if u and not u["password_hash"] and u["status"] == "approved":
            return fail("此帳號尚未設定密碼，請聯絡管理員重設密碼")
        return fail("帳號或密碼錯誤")
    if u["status"] == "pending":
        return fail("帳號審核中，管理員核准後即可登入")
    if u["status"] == "rejected":
        return fail("帳號未通過審核" + (f"：{u['review_note']}" if u["review_note"] else ""))
    if u["status"] == "disabled":
        return fail("此帳號已被停用，請聯絡管理員")

    _clear_fails(keys)
    request.session.clear()
    request.session["user"] = {"id": u["id"], "name": u["name"], "role": u["role"], "username": u["username"]}
    return RedirectResponse(safe_next(next), status_code=303)


@router.get("/api/admin/pending-count")
def api_pending_count(request: Request):
    require_admin_page(request)
    return {"count": pending_count()}


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/", status_code=303)


# ---------------------------------------------------------------------------
# 註冊
# ---------------------------------------------------------------------------
@router.get("/register", response_class=HTMLResponse)
def register_page(request: Request):
    if current_user(request):
        return RedirectResponse("/", status_code=303)
    return render(request, "register.html", error="", form={})


@router.post("/register")
def register(
    request: Request,
    username: str = Form(...),
    name: str = Form(...),
    email: str = Form(""),
    role: str = Form("user"),
    password: str = Form(...),
    password2: str = Form(...),
):
    form = {"username": username.strip(), "name": name.strip(), "email": email.strip(), "role": role}

    def fail(msg):
        return render(request, "register.html", error=msg, form=form)

    if not USERNAME_RE.match(form["username"]):
        return fail("帳號需為 3～30 個英文字母、數字或 _ . -（建議使用學號或教職員編號）")
    if not form["name"] or len(form["name"]) > 50:
        return fail("請填寫姓名（50 字以內）")
    if form["email"] and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", form["email"]):
        return fail("Email 格式不正確")
    if role not in SELF_REGISTER_ROLES:
        return fail("身分只能選擇學生或教師")
    rule = check_password_rule(password)
    if rule:
        return fail(rule)
    if password != password2:
        return fail("兩次輸入的密碼不一致")

    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """INSERT INTO users (username, name, email, role, status, password_hash)
                   VALUES (%s, %s, %s, %s, 'pending', %s)""",
                (form["username"], form["name"], form["email"] or None, role, hash_password(password)),
            )
    except pg_errors.UniqueViolation as e:
        if "username" in str(e):
            return fail("這個帳號已經有人註冊了")
        return fail("這個姓名已經有人使用，請加上系級或其他可辨識的文字，例如「王小明（資管三）」")
    return RedirectResponse("/login?msg=" + quote("註冊成功！管理員核准後即可登入"), status_code=303)


# ---------------------------------------------------------------------------
# 我的帳號（修改密碼）
# ---------------------------------------------------------------------------
@router.get("/account", response_class=HTMLResponse)
def account_page(request: Request):
    if not current_user(request):
        return RedirectResponse("/login?next=/account", status_code=303)
    return render(request, "account.html", error="", ok="")


@router.post("/account/password")
def change_password(request: Request, old_password: str = Form(...), new_password: str = Form(...), new_password2: str = Form(...)):
    user = current_user(request)
    if not user:
        return RedirectResponse("/login?next=/account", status_code=303)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT password_hash FROM users WHERE id = %s", (user["id"],))
        row = cur.fetchone()
        if not row or not verify_password(old_password, row["password_hash"]):
            return render(request, "account.html", error="目前密碼不正確", ok="")
        rule = check_password_rule(new_password)
        if rule:
            return render(request, "account.html", error=rule, ok="")
        if new_password != new_password2:
            return render(request, "account.html", error="兩次輸入的新密碼不一致", ok="")
        cur.execute("UPDATE users SET password_hash = %s WHERE id = %s", (hash_password(new_password), user["id"]))
    return render(request, "account.html", error="", ok="密碼已更新")


# ---------------------------------------------------------------------------
# 管理員：帳號審核與管理
# ---------------------------------------------------------------------------
@router.get("/admin/users", response_class=HTMLResponse)
def admin_users_page(request: Request, status: str = "pending", q: str = "", msg: str = ""):
    user = current_user(request)
    if not user:
        return RedirectResponse("/login?next=/admin/users", status_code=303)
    if user.get("role") != "admin":
        raise HTTPException(403, "僅管理員可以使用此功能")
    where, params = [], []
    if status in STATUS_TEXT:
        where.append("status = %s"); params.append(status)
    if q.strip():
        where.append("(username ILIKE %s OR name ILIKE %s OR email ILIKE %s)"); params += [f"%{q.strip()}%"] * 3
    with get_conn() as conn, conn.cursor() as cur:
        # 每個帳號的借用、課程數（刪除帳號時會一起刪除，先讓管理員看到）
        has_courses = _courses_ready(cur)
        course_cnt = "(SELECT count(*) FROM courses c WHERE c.teacher_id = users.id)" if has_courses else "0"
        sql = ("SELECT id, username, name, email, role, status, review_note, created_at, reviewed_at, "
               "(password_hash IS NOT NULL) AS has_password, "
               "(SELECT count(*) FROM bookings b WHERE b.user_id = users.id) AS booking_count, "
               f"{course_cnt} AS course_count FROM users"
               + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY created_at DESC, id DESC")
        cur.execute(sql, params)
        rows = cur.fetchall()
        cur.execute("SELECT status, count(*) AS n FROM users GROUP BY status")
        counts = {r["status"]: r["n"] for r in cur.fetchall()}
    return render(request, "admin_users.html", rows=rows, counts=counts, status=status, q=q, msg=msg)


def _back(status: str, msg: str):
    return RedirectResponse(f"/admin/users?status={quote(status)}&msg={quote(msg)}", status_code=303)


@router.post("/admin/users/{user_id}/review")
def review_user(request: Request, user_id: int, action: str = Form(...), note: str = Form(""), back: str = Form("pending")):
    admin = require_admin_page(request)
    if action not in ("approve", "reject", "disable", "enable"):
        raise HTTPException(400, "未知的操作")
    if user_id == admin["id"] and action in ("reject", "disable"):
        return _back(back, "不能停用或退件自己的帳號")
    new_status = {"approve": "approved", "reject": "rejected", "disable": "disabled", "enable": "approved"}[action]
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE users SET status = %s, review_note = %s, reviewed_at = now()
               WHERE id = %s RETURNING username""",
            (new_status, note.strip() or None, user_id),
        )
        row = cur.fetchone()
    if not row:
        return _back(back, "找不到該帳號")
    return _back(back, f"已將 {row['username']} 設為「{STATUS_TEXT[new_status]}」")


@router.post("/admin/users/{user_id}/role")
def change_role(request: Request, user_id: int, role: str = Form(...), back: str = Form("all")):
    admin = require_admin_page(request)
    if role not in ROLE_TEXT:
        raise HTTPException(400, "未知的身分")
    if user_id == admin["id"] and role != "admin":
        return _back(back, "不能移除自己的管理員身分")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE users SET role = %s WHERE id = %s RETURNING username", (role, user_id))
        row = cur.fetchone()
    return _back(back, f"已將 {row['username']} 的身分改為「{ROLE_TEXT[role]}」" if row else "找不到該帳號")


def _courses_ready(cur) -> bool:
    cur.execute("SELECT to_regclass('public.courses') IS NOT NULL AS ok")
    return cur.fetchone()["ok"]


@router.post("/admin/users/{user_id}/delete")
def delete_user(request: Request, user_id: int, back: str = Form("all")):
    """刪除帳號，連同此帳號的借用紀錄（模組二）與登記的課程（模組三，志願與選課名單會連帶刪除）。"""
    admin = require_admin_page(request)
    if user_id == admin["id"]:
        return _back(back, "不能刪除自己的帳號")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT username, role FROM users WHERE id = %s", (user_id,))
        target = cur.fetchone()
        if not target:
            return _back(back, "找不到該帳號")
        if target["role"] == "admin":
            cur.execute("SELECT count(*) AS n FROM users WHERE role = 'admin' AND status = 'approved' AND id <> %s", (user_id,))
            if cur.fetchone()["n"] == 0:
                return _back(back, "系統至少要保留一個管理員帳號")
        cur.execute("DELETE FROM bookings WHERE user_id = %s", (user_id,))       # booking_items 會連帶刪除
        n_bookings = cur.rowcount
        n_courses = 0
        if _courses_ready(cur):
            cur.execute("DELETE FROM courses WHERE teacher_id = %s", (user_id,))  # 志願、選課名單會連帶刪除
            n_courses = cur.rowcount
        try:
            cur.execute("DELETE FROM users WHERE id = %s", (user_id,))
        except pg_errors.ForeignKeyViolation:
            raise HTTPException(409, "此帳號仍有其他資料關聯，無法刪除，請改用「停用帳號」")
    extra = []
    if n_bookings:
        extra.append(f"{n_bookings} 筆借用紀錄")
    if n_courses:
        extra.append(f"{n_courses} 門課程")
    return _back(back, f"已刪除帳號 {target['username']}" + (f"（連同 {'、'.join(extra)}）" if extra else ""))


@router.post("/admin/users/{user_id}/reset-password")
def reset_password(request: Request, user_id: int, back: str = Form("all")):
    require_admin_page(request)
    temp = "Ncnu" + secrets.token_hex(3)   # 例如 Ncnu3fa91c，符合密碼規則
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE users SET password_hash = %s WHERE id = %s RETURNING username", (hash_password(temp), user_id))
        row = cur.fetchone()
    if not row:
        return _back(back, "找不到該帳號")
    # 直接顯示在頁面上，不放進網址，避免臨時密碼留在瀏覽紀錄
    return admin_users_page(request, status=back, msg=f"已重設 {row['username']} 的密碼為：{temp}（請通知對方登入後立即修改）")
