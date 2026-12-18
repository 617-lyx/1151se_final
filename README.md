# 管院空間與教學資源整合系統

國立暨南國際大學 SE 1151 軟體工程期末專案（第 16 組）。
整合管理學院的空間查詢、空間／物品借用、教學排課，三個模組共用同一套帳號與資料庫。

## 功能模組

| 模組 | 網址 | 主要檔案 | 負責人 |
|---|---|---|---|
| 共用：帳號註冊、審核、登入、登出 | `/login`、`/register`、`/account`、`/admin/users` | `app/auth.py` | 盧德展 |
| 模組一：管院空間查詢 | `/spaces` | `app/spaces.py`、`templates/spaces.html` | 盧德展 |
| 模組二：空間／物品預約借用 | `/booking` | `app/booking.py`、`templates/booking.html` | 陳芃叡 |
| 模組三：志願排課與選課 | `/schedule` | `app/schedule.py`、`templates/schedule.html` | （模組三負責人） |

- **模組一**：免登入查詢空間（大樓／樓層／類型／人數／關鍵字篩選）、管院官方樓層平面圖、360 全景照片、即時顯示「上課中／借用中／空閒」與每週課表＋借用；管理員可新增、修改、刪除空間並在平面圖上標示位置。
- **共用帳號**：註冊（學生／教師）→ 管理員審核 → 登入；管理員可改身分、重設密碼、停用帳號。密碼以 PBKDF2-SHA256 加鹽雜湊儲存。

## 技術架構

- 後端：Python 3.12 以上、FastAPI、Jinja2
- 資料庫：PostgreSQL（組內共用 Neon 雲端資料庫）
- 前端：原生 HTML／CSS／JavaScript；360 全景使用 [Pannellum](https://pannellum.org/)（CDN 載入）
- 平面圖：管理學院官方樓層導覽圖（從學校網站載入）

> 資料庫、平面圖與 Pannellum 都需要網路，demo 前請先確認網路正常。

## 安裝與啟動（Windows）

```
git clone https://github.com/617-lyx/1151se_final.git
cd 1151se_final
py -m pip install -r requirements.txt
```

複製 `.env.example` 並改名為 `.env`，填入以下設定（**`.env` 不要 commit**）：

| 變數 | 說明 |
|---|---|
| `DATABASE_URL` | Neon 資料庫連線字串（向組員索取） |
| `SESSION_SECRET_KEY` | Session 金鑰，組員要用同一組。產生方式：`py -c "import secrets; print(secrets.token_hex(32))"`。沒設定也能啟動，但伺服器重開後大家要重新登入 |
| `DEFAULT_ADMIN_PASSWORD` | 選填。資料庫第一次建立 `admin` 帳號時使用的密碼；不填會隨機產生並印在終端機 |

啟動：

```
py -m uvicorn app.main:app --reload
```

打開 http://127.0.0.1:8000 。demo 時建議拿掉 `--reload`。

資料表不需要手動建立：伺服器啟動時，各模組會自動建立或補上自己需要的資料表與欄位（可重複執行）。`db/` 資料夾裡的 SQL 檔留給組員參考。

## 帳號

- 第一次啟動時，如果資料庫裡沒有 `admin` 帳號，會自動建立一個管理員帳號 `admin`，密碼見上表。**登入後請立即到「我的帳號」修改密碼。**
- 已經存在的 `admin` 帳號不會被覆蓋。
- 一般使用者從首頁「註冊」申請，管理員在「帳號審核」核准後即可登入。

## 分支與 PR 流程

- 主分支：`feat/module2-booking`（目前的預設分支）
- 開發新功能時從主分支開新分支，完成後 push 並開 PR 合併回主分支：

```
git checkout feat/module2-booking
git pull
git checkout -b feat/你的功能名稱
（修改、測試）
git add 具體的檔案路徑
git commit -m "模組X：做了什麼"
git push -u origin feat/你的功能名稱
```

- `git add` 請列出具體檔案，不要用 `git add .`，避免把 `.env` 或 `__pycache__` 傳上去。
