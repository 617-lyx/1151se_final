/* =========================================================================
   語言切換（繁體中文 ⇄ English）
   做法：頁面照常用中文產生，切到英文時在瀏覽器端依字典翻譯畫面上的文字，
   並監看之後動態產生的內容（列表、對話框、提示訊息、後端回傳的錯誤訊息）。
   1. 整段完全相符 → 直接換成英文
   2. 含數字／日期的句子 → 用 PATTERNS 轉換
   3. 其他 → 把字典裡出現的片語換成英文（使用者輸入的課程名稱等不會被改）
   語言記在 localStorage 與 cookie（lang=en / zh）。
   ========================================================================= */
(function () {
  "use strict";

  function readLang() {
    try { const v = localStorage.getItem("lang"); if (v) return v; } catch (e) {}
    const m = document.cookie.match(/(?:^|;\s*)lang=(en|zh)/);
    return m ? m[1] : "zh";
  }
  const LANG = readLang() === "en" ? "en" : "zh";
  window.I18N_LANG = LANG;

  window.setLang = function (lang) {
    try { localStorage.setItem("lang", lang); } catch (e) {}
    document.cookie = "lang=" + lang + "; path=/; max-age=31536000; samesite=lax";
    location.reload();
  };

  if (LANG !== "en") return;

  document.documentElement.lang = "en";
  document.documentElement.classList.add("lang-en", "i18n-pending");
  setTimeout(() => document.documentElement.classList.remove("i18n-pending"), 1500);

  // ------------------------------------------------------------------ 字典：完整句子／詞
  const D = {
    // 輸入框提示文字
    "例如 4、B1": "e.g. 4, B1", "例如 s111213000@mail1.ncnu.edu.tw": "e.g. s111213000@mail1.ncnu.edu.tw", "例如 一般教室": "e.g. Classroom",
    "例如 投影機、麥克風、電腦、白板": "e.g. projector, microphone, computer, whiteboard", "例如 管457": "e.g. 管457", "例如 管理學院": "e.g. College of Management",
    "借用紀錄與課表上會顯示這個名字": "Shown on bookings and timetables", "其他補充說明": "Other notes",
    "搜尋帳號、姓名、Email": "Search username, name, email", "搜尋編號、教室、借用人、物品…": "Search ID, room, borrower, items…",
    "搜尋課程名稱、老師或教室": "Search course, teacher or room", "編號、類型、樓層、設備、課程、老師…": "Code, type, floor, equipment, course, teacher…",
    // 導覽列、頁尾、共用
    "管院空間整合系統": "CM Space System",
    "管院空間與教學資源整合系統": "College of Management Space & Teaching Resources System",
    "首頁": "Home", "空間查詢": "Spaces", "預約借用": "Bookings", "志願排課": "Scheduling", "帳號審核": "Accounts",
    "登入": "Log in", "註冊": "Sign up", "登出": "Log out", "我的帳號": "My account", "我的借用": "My bookings",
    "開啟選單": "Open menu", "回首頁": "Home", "回上一頁": "Back", "主要導覽": "Main navigation",
    "國立暨南國際大學 管理學院 ・ 空間與教學資源整合系統（SE 1151 第 16 組）": "National Chi Nan University · College of Management · Space & Teaching Resources System (SE 1151 Team 16)",
    "・ 平面圖與教室照片來源：": "· Floor plans and room photos:\u00a0",
    "平面圖與教室照片來源：": "Floor plans and room photos:",
    "管理學院網站": "College of Management website",
    "管理學院網站・教室空間": "College of Management website · Classrooms",
    "照片來源：": "Photo source:",
    "取消": "Cancel", "確定": "OK", "關閉": "Close", "關閉 ✕": "Close ✕", "儲存": "Save", "儲存修改": "Save changes",
    "刪除": "Delete", "編輯": "Edit", "移除": "Remove", "上傳": "Upload", "上傳中…": "Uploading…", "搜尋": "Search",
    "重試": "Retry", "重新整理": "Refresh", "重新載入": "Reload", "載入中…": "Loading…", "送出中": "Submitting",
    "請確認": "Please confirm", "注意": "Note", "錯誤": "Error", "操作": "Actions", "狀態": "Status", "全部": "All",
    "顯示": "Show", "說明": "Description", "備註": "Notes", "日期": "Date", "開始": "Start", "結束": "End",
    "請先登入": "Please log in first", "仍要送出": "Submit anyway", "我知道了": "Got it", "保留": "Keep",
    "（選填）": "(optional)", "（無）": "(none)", "（不填）": "(none)", "不限": "Any", "/ 不限": "/ Any",
    "暫時無法載入": "Temporarily unavailable", "找不到資料": "No data found", "操作失敗": "Action failed",

    // 錯誤頁與系統訊息
    "找不到頁面": "Page not found",
    "你要找的頁面不存在，可能是網址打錯了，或頁面已經移除。": "The page you're looking for doesn't exist. The URL may be wrong, or the page was removed.",
    "權限不足": "Permission denied", "請求格式錯誤": "Bad request", "不支援的操作方式": "Method not allowed",
    "系統暫時無法使用，請稍後再試": "The system is temporarily unavailable. Please try again later.",
    "系統發生錯誤": "Something went wrong", "欄位格式錯誤，請檢查輸入內容": "Some fields are invalid. Please check your input.",
    "輸入資料格式不正確": "The input format is incorrect", "資料衝突，請重新整理後再試": "Data conflict. Please refresh and try again.",
    "檔案太大": "File too large", "無法連線到伺服器，請稍後再試": "Can't reach the server. Please try again later.",
    "目前沒有網路連線，請檢查網路後再試": "You're offline. Check your connection and try again.",
    "目前沒有網路連線，資料可能不是最新的": "You're offline. Data may be out of date.",
    "網路已恢復連線": "Back online", "登入已逾時，請重新登入": "Your session expired. Please log in again.",
    "登入已失效，請回首頁重新登入": "Your session expired. Please log in again from the home page.",
    "請先登入後再進行操作": "Please log in before doing this",
    "系統暫時連不上資料庫，可能是網路不穩。請確認網路連線後重新整理頁面。": "The system can't reach the database right now. Check your connection and refresh the page.",

    // 首頁
    "NCNU ・ COLLEGE OF MANAGEMENT": "NCNU · COLLEGE OF MANAGEMENT",
    "查詢管理學院每一間教室的位置、照片與即時使用狀況，線上申請借用空間與器材，並完成教師志願排課與學生選課，一站搞定。":
      "Find every College of Management room's location, photos and live status, request rooms and equipment online, and handle teacher scheduling and student course selection, all in one place.",
    "查詢空間": "Find a room", "申請借用": "Request a booking", "審核借用": "Review bookings", "註冊帳號": "Sign up",
    "間教室目前空閒": "rooms free now", "間正在上課或借用": "rooms in class or booked", "堂今日課程": "classes today", "筆今日借用預約": "bookings today",
    "你的待辦": "Your to-dos", "目前沒有待辦事項": "Nothing to do right now",
    "功能": "Features", "點選卡片進入": "Choose a card to start", "免登入": "No login", "需登入": "Login required",
    "空間資訊與查詢": "Room information", "依樓層、類型、人數、設備或課程名稱找教室。": "Find rooms by floor, type, capacity, equipment or course.",
    "官方樓層平面圖標示位置": "Locations on official floor plans", "實景照片與 360° 環景": "Photos and 360° views",
    "即時「上課中／借用中／空閒」": "Live “in class / booked / free” status", "開始查詢 →": "Start searching →", "開始查詢": "Start searching",
    "空間與物品預約借用": "Room & equipment booking", "申請教室時段與鑰匙、投影筆、筆電等器材借用。": "Book rooms and borrow keys, presenters, laptops and more.",
    "送出前即時檢查衝突": "Conflicts checked before you submit", "線上審核、借出與歸還": "Online review, pickup and return",
    "同時段只會核准一筆": "Only one approval per time slot", "申請借用 →": "Request a booking →",
    "志願排課與選課": "Scheduling & course selection", "教師登記課程與教室志願，管理員排定教室，學生線上選課。": "Teachers register courses and room preferences, admins assign rooms, and students enroll online.",
    "依志願自動排定教室": "Auto-assign rooms by preference", "週課表拖曳調整": "Drag to adjust the weekly timetable",
    "學生選課與個人課表": "Student enrollment and personal timetable", "前往排課 →": "Go to scheduling →",
    "第一次使用？": "First time here?", "三個步驟開始": "Get started in three steps",
    "使用學號或教職員編號註冊，選擇學生或教師身分。": "Sign up with your student or staff ID and choose student or teacher.",
    "等待審核": "Wait for approval", "管理員核准帳號後即可登入。不登入也能先查詢空間。": "Log in once an admin approves your account. You can browse rooms without logging in.",
    "開始使用": "Start using it", "申請借用教室與器材，或登記課程、線上選課。": "Book rooms and equipment, or register courses and enroll online.",
    "審核借用申請、處理器材借出與歸還。核准一筆申請時，同時段其他待審核申請會自動退件。": "Review booking requests and handle pickups and returns. Approving one request automatically rejects other pending requests for the same slot.",

    // 登入／註冊／帳號
    "帳號": "Username", "密碼": "Password", "姓名": "Name", "身分": "Role", "學生": "Student", "教師": "Teacher",
    "學號或教職員編號": "Student or staff ID", "管院空間與教學資源整合系統": "College of Management Space & Teaching Resources System",
    "還沒有帳號？": "No account yet?", "立即註冊": "Sign up now", "不需登入也可以": "You can also", "瀏覽空間資訊": "browse rooms without logging in",
    "已經有帳號？": "Already have an account?", "顯示密碼": "Show password", "隱藏密碼": "Hide password",
    "學生 / 一般使用者": "Student / general user", "空間管理員": "Space admin", "確認密碼": "Confirm password",
    "3～30 個英文字母、數字或 _ . -，登入時使用": "3–30 letters, digits or _ . -, used to log in",
    "至少 8 個字元，需包含英文字母與數字": "At least 8 characters with letters and numbers",
    "送出後需經管理員審核，核准後即可登入": "After you submit, an admin reviews your account; you can log in once approved",
    "送出註冊申請": "Submit sign-up", "修改密碼": "Change password", "目前密碼": "Current password", "新密碼": "New password",
    "確認新密碼": "Confirm new password", "更新密碼": "Update password",
    "帳號或密碼錯誤": "Incorrect username or password",
    "此帳號尚待管理員審核，核准後即可登入": "This account is waiting for admin approval",
    "此帳號已被停用，請洽管理員": "This account has been disabled. Contact an admin.",
    "註冊申請已送出，請等待管理員審核": "Sign-up submitted. Please wait for admin approval.",
    "密碼已更新": "Password updated", "兩次輸入的密碼不一致": "The passwords don't match",
    "目前密碼不正確": "Current password is incorrect",

    // 帳號審核
    "帳號審核與管理": "Account review & management", "目前登入：": "Logged in as:", "待審核": "Pending", "已核准": "Approved",
    "已退件": "Rejected", "已停用": "Disabled", "核准": "Approve", "退件": "Reject", "停用帳號": "Disable account",
    "重新啟用": "Re-enable", "重設密碼": "Reset password", "刪除帳號": "Delete account", "尚未設定密碼": "No password set",
    "目前沒有待審核的帳號": "No accounts waiting for review", "沒有符合的帳號": "No matching accounts", "姓名 / Email": "Name / Email",
    "申請時間": "Requested",

    // 空間查詢
    "不用登入就能查詢；登入後可以直接預約借用。": "No login needed to browse; log in to book directly.",
    "＋ 新增空間": "+ Add room", "新增空間": "Add room", "空間列表": "Room list", "平面圖": "Floor plan",
    "大樓": "Building", "樓層": "Floor", "類型": "Type", "容納人數至少": "Min. capacity", "例如 50": "e.g. 50", "關鍵字": "Keyword",
    "編號、類型、樓層、設備、課程、老師": "Code, type, floor, equipment, course, teacher",
    "排序": "Sort", "依編號": "By code", "空閒優先": "Free first", "人數多 → 少": "Capacity high → low", "人數少 → 多": "Capacity low → high",
    "只看目前空閒": "Free now only", "清除條件": "Clear filters", "目前空閒": "Free now", "使用中": "In use",
    "尚無照片": "No photos", "照片無法載入": "Photo unavailable", "照片無法載入（需要網路連線）": "Photo unavailable (needs internet)",
    "圖片無法載入": "Image unavailable", "沒有符合條件的空間": "No rooms match your filters", "載入空間資料中…": "Loading rooms…",
    "此樓層尚無空間": "No rooms on this floor", "平面圖載入中…": "Loading floor plan…",
    "※ 平面圖取自管理學院官方樓層導覽圖（圖上文字為官方標示），教室位置由管理員於「編輯」中點選平面圖調整。符合篩選條件的空間以藍色標示，紅色＝目前上課中或借用中，點選可查看詳細資訊與每週課表、借用狀況。":
      "※ Floor plans come from the College of Management's official floor guide (labels on the map are official). Admins set each room's position under Edit. Rooms matching your filters are highlighted; red means in class or booked. Click a room for details, its weekly timetable and bookings.",
    "目前狀態": "Status", "容納人數": "Capacity", "設備": "Amenities", "位置": "Location",
    "使用狀況（課程＋借用）": "Usage (courses + bookings)", "‹ 上週": "‹ Last week", "本週": "This week", "下週 ›": "Next week ›",
    "‹ 上一週": "‹ Previous week", "下一週 ›": "Next week ›",
    "無課程／借用": "No courses or bookings", "預約借用此空間": "Book this room", "複製連結": "Copy link",
    "已複製連結，可以貼給同學或老師": "Link copied. Share it with classmates or teachers.",
    "實景照片": "Photos", "照片": "Photos", "360 全景照片": "360° photo", "拖曳畫面可 360° 環顧，滾輪縮放": "Drag to look around 360°, scroll to zoom",
    "※ 此空間尚未上傳 360° 實景，目前顯示的是示範全景（拖曳可環顧）": "※ No 360° photo has been uploaded for this room yet; this is a sample panorama (drag to look around).",
    "無法載入 360 檢視器，請確認網路連線": "Can't load the 360° viewer. Check your internet connection.",
    "點擊載入全景": "Click to load panorama", "您的瀏覽器不支援 WebGL": "Your browser doesn't support WebGL",
    "點擊開啟原圖": "Click to open the original", "切換到 360° 全景": "Switch to 360° view", "切換回實景照片": "Switch back to photos",
    "編輯空間：": "Edit room:", "新空間": "New room", "空間編號 *": "Room code *", "類型 *": "Type *", "顯示名稱": "Display name",
    "由「類型＋人數」自動產生，預約借用頁面會顯示這個名稱": "Generated from type + capacity; shown on the booking page",
    "平面圖位置（點一下平面圖設定位置，紅色為此空間）": "Position on floor plan (click to set; red is this room)",
    "請上傳 2:1 的等距長方投影（equirectangular）照片，手機的「全景／360 相片」或 Google 街景 App 拍攝即可。超過 4096px 寬會自動縮小。":
      "Upload a 2:1 equirectangular photo. A phone's panorama / 360° photo or the Google Street View app works. Images wider than 4096px are resized.",
    "尚未上傳，目前顯示示範全景": "Not uploaded yet; showing a sample panorama", "已上傳實景全景照片（重新上傳會覆蓋）": "360° photo uploaded (uploading again replaces it)",
    "移除全景照片": "Remove 360° photo", "全景照片上傳成功": "360° photo uploaded", "已移除全景照片": "360° photo removed",
    "請先選擇照片檔案": "Choose a photo first", "請先儲存空間資料，再上傳全景照片": "Save the room first, then upload a 360° photo",
    "已新增，現在可以上傳 360 全景照片": "Room added. You can upload a 360° photo now.",
    "請填寫空間編號與類型": "Enter a room code and type", "已儲存": "Saved", "刪除空間": "Delete room",
    "確定要移除這個空間的 360° 全景照片？": "Remove this room's 360° photo?",
    "平面圖無法載入（需要網路連線），教室位置仍可點選": "Floor plan unavailable (needs internet); rooms are still clickable",
    "樓梯": "Stairs", "走　廊": "Corridor", "地下": "B", "管理學院": "College of Management", "教室": "Room", "空間": "Room",

    // 空間類型、物品
    "一般教室": "Classroom", "個案教室": "Case classroom", "個案階梯教室": "Tiered case classroom", "會議室": "Meeting room",
    "會議廳": "Auditorium", "未來教室": "Future classroom", "研討室": "Seminar room", "電腦教室": "Computer lab",
    "鑰匙": "Key", "投影筆": "Presenter", "筆電": "Laptop",

    // 預約借用
    "選擇教室與時段，送出前即可看到是否會跟其他借用或課程衝突。": "Pick a room and time; you'll see any clash with other bookings or courses before submitting.",
    "空間與物品借用審核": "Room & equipment booking review",
    "請先登入": "Please log in", "預約借用需要登入後才能使用。還沒有帳號嗎？註冊後經管理員審核即可使用。": "You need to log in to book. No account? Sign up and an admin will approve it.",
    "今日待借出": "To hand out today", "借出中": "Borrowed", "逾時未歸還": "Overdue", "逾時未還": "Overdue", "（逾時未還）": "(overdue)",
    "待審核申請": "Pending requests", "空間／教室": "Room", "— 僅借用物品（不借教室） —": "— Equipment only (no room) —",
    "— 僅借用物品（教室清單載入失敗） —": "— Equipment only (room list failed to load) —",
    "日期與時段": "Date and time", "時段（24 小時制）": "Time (24-hour)", "附帶借用物品（可複選）": "Also borrow (choose any)",
    "送出借用申請": "Submit request", "當天使用狀況": "Usage that day", "這間教室的一週狀況": "This room's week",
    "我的借用紀錄": "My bookings", "所有借用申請": "All booking requests", "匯出 CSV": "Export CSV", "匯出目前篩選結果": "Export the current results",
    "已借出": "Borrowed", "已歸還": "Returned", "已取消": "Cancelled", "借用人": "Borrower", "借用日期": "Date",
    "物品／課程": "Items / course", "審核意見": "Review note", "取消借用": "Cancel booking", "註記借出": "Mark as borrowed",
    "確認歸還": "Confirm return", "已確認歸還": "Return confirmed", "已註記借出": "Marked as borrowed",
    "核准借用申請": "Approve request", "退件借用申請": "Reject request", "審核意見（選填）": "Review note (optional)",
    "退件原因（必填，申請人會看到）": "Reason for rejection (required; the requester will see it)",
    "請改借其他教室": "Please book another room", "時段已有其他活動": "The slot has another event", "申請資訊不完整": "The request is incomplete",
    "此空間不開放借用": "This room can't be booked", "使用後請恢復桌椅": "Please reset the furniture after use", "請保持教室整潔": "Please keep the room clean",
    "請準時歸還鑰匙": "Please return the key on time",
    "已核准借用": "Booking approved", "僅借物品": "Equipment only", "僅借用物品": "Equipment only",
    "整天都可借用": "Available all day", "目前可以借用": "available", "你選的時段": "Your selection",
    "正在查詢": "Checking", "正在查詢…": "Checking…", "目前是「僅借用物品」，不需要看教室課表。": "This is an equipment-only request; no room timetable needed.",
    "僅借用物品時，請至少勾選一項器材": "Choose at least one item for an equipment-only request",
    "沒有資料可以匯出": "Nothing to export", "重複申請": "Duplicate request", "無法載入借用資料：": "Couldn't load bookings:",
    "教室清單載入失敗：": "Couldn't load rooms:", "結束時間必須晚於開始時間": "The end time must be after the start time",
    "結束時間要晚於開始時間": "The end time must be after the start time",
    "不能預約過去的日期": "You can't book a past date", "開始時間已經過了，請選擇之後的時段": "That start time has passed. Choose a later time.",
    "你已經申請過這個時段（待審核中），再送一次會重複申請": "You already requested this slot (pending). Sending again creates a duplicate.",
    "其他使用者": "Another user", "課程": "Course",

    // 志願排課
    "教師登記課程時段與教室志願，管理員依志願排定教室，並以週課表檢視所有排課狀態。": "Teachers register course times and room preferences; admins assign rooms by preference and review everything on the weekly timetable.",
    "志願排課需要登入後才能使用。": "You need to log in to use scheduling.",
    "全部課程": "All courses", "週課表": "Timetable", "衝突清單": "Conflicts", "選課": "Enroll", "我的課表": "My timetable", "我的課程": "My courses",
    "登記新課程": "Register a course", "課程名稱": "Course name", "開課學院": "College", "開課系所": "Department", "授課老師": "Teacher",
    "請選擇學院": "Choose a college", "請選擇系所": "Choose a department", "請選擇老師": "Choose a teacher", "請選擇開課系所": "Choose a department",
    "清單為身分為「教師」的使用者（教師需先以教師身分登入過一次）。": "Lists users with the Teacher role (teachers must have logged in once).",
    "上課日期": "Class date", "上課節次": "Periods", "上課時間": "Time", "上課教室": "Room",
    "可勾選多個節次；不連續的節次（例如 ab 和 e）會自動拆成多門課登記。": "Pick one or more periods; non-consecutive periods (e.g. ab and e) are registered as separate courses.",
    "每週重複上課": "Repeats weekly", "從上課日期起每週同一天、同一時段上課，最長一年。": "Repeats on the same day and time each week from the class date, up to one year.",
    "重複到（含）此日期": "Repeat until (inclusive)", "第一志願教室": "1st choice room", "第二志願教室": "2nd choice room", "第三志願教室": "3rd choice room",
    "送出課程登記": "Register course", "取消編輯": "Cancel editing", "所有課程": "All courses", "全部老師": "All teachers", "全部狀態": "All statuses",
    "依志願自動排定": "Auto-assign by preference", "依登記先後處理「待排定」與「無法排定」的課程，依序嘗試第一、二、三志願。": "Processes “unscheduled” and “can't schedule” courses in registration order, trying the 1st, 2nd and 3rd choices.",
    "老師": "Teacher", "教室志願": "Room preferences", "排定結果": "Result", "選課人數": "Enrolled", "目前沒有課程": "No courses yet",
    "待排定": "Unscheduled", "已排定": "Scheduled", "無法排定": "Can't schedule", "管理員指定": "Assigned by admin",
    "名單": "Roster", "指定教室": "Assign room", "系所未設定": "No department", "尚無志願": "No preferences", "志願": "Preference",
    "全部教室": "All rooms", "全部學院": "All colleges", "全部系所": "All departments", "全部星期": "All days",
    "管理員可以直接拖曳課程改日期與節次，或拖曳課程下緣調整節數，放開後會自動對齊節次並立即存檔。": "Admins can drag a course to change its day and periods, or drag its bottom edge to change its length. It snaps to periods and saves on release.",
    "時間衝突課程清單": "Courses with conflicts", "目前沒有任何衝突的課程": "No conflicting courses",
    "同一位老師、時間重疊": "Same teacher, overlapping time", "同一間排定教室、時間重疊": "Same assigned room, overlapping time",
    "兩門已排定的課程被排在同一間教室的同一時段": "Two scheduled courses share a room at the same time",
    "同一位老師同時段有兩門課": "A teacher has two courses at the same time", "排定教室與借用重疊": "Assigned room overlaps a booking",
    "已排定的課程與已核准／借出中的借用撞到": "A scheduled course clashes with an approved or borrowed booking",
    "可改用「指定教室」手動排定，或調整課程時間": "Use “Assign room” to schedule manually, or change the course time",
    "志願皆衝突、無法排定": "All preferences conflict; can't schedule", "志願皆衝突，無法排定": "All preferences conflict; can't schedule",
    "志願教室皆已被佔用": "All preferred rooms are taken",
    "只有已排定教室的課程開放選課；人數上限為排定教室的容量。": "Only courses with an assigned room are open; the limit is the room's capacity.",
    "只顯示可加選": "Open courses only", "只顯示已選": "Enrolled only", "加選": "Enroll", "退選": "Drop", "已選": "Enrolled", "額滿": "Full", "已額滿": "Full",
    "只顯示你已選的課程，點選課程可查看詳細資訊或退選。": "Shows only your courses. Click a course for details or to drop it.",
    "已選課程": "Enrolled courses", "與其他已選課程時間衝突": "Clashes with another enrolled course", "選課名單": "Roster",
    "目前還沒有學生選這門課": "No students have enrolled yet", "選課時間": "Enrolled at",
    "此課程已異動": "This course has changed", "此課程已異動（時間或教室改變）": "This course has changed (time or room)",
    "教室待排定": "Room not yet assigned", "時間衝突": "Time conflict", "衝突": "Conflict", "在週課表查看": "View on timetable",
    "指定排定教室": "Assign a room", "排定教室（可選志願以外的教室）": "Room (can be outside the preferences)",
    "（取消排定，回到待排定）": "(Unassign; back to unscheduled)", "排定中…": "Assigning…",
    "提醒：修改日期、時間、重複設定或志願後，排定結果會清空並回到「待排定」。": "Note: changing the date, time, repeat or preferences clears the assignment and returns the course to “unscheduled”.",
    "課程已登記！目前狀態為「待排定」，請等待管理員排定教室。": "Course registered. It's unscheduled until an admin assigns a room.",
    "課程已修改。": "Course updated.", "課程已修改。因日期、時間或志願有變更，排定結果已清空，回到「待排定」。": "Course updated. The date, time or preferences changed, so the assignment was cleared.",
    "課程名稱不可空白": "Enter a course name", "請至少勾選一個上課節次": "Choose at least one period", "課程不可跨日": "A course can't span two days",
    "放不下：課程會超過最後一節（m 22:20）": "Doesn't fit: the course would run past the last period (m 22:20)",
    "無法載入日曆元件（FullCalendar），請確認網路連線後重新整理頁面。": "Couldn't load the calendar (FullCalendar). Check your connection and refresh.",
    "確定要依志願自動排定所有「待排定」與「無法排定」的課程嗎？": "Auto-assign all unscheduled and can't-schedule courses by preference?",
    "儲存失敗，已還原：": "Save failed and was undone:", "超過教室容量": "Over room capacity", "每週": "Weekly", "日": "Sun",

    "依樓層、類型、人數、設備或課程找教室，點選查看照片、位置與每週使用狀況。": "Find rooms by floor, type, capacity, equipment or course; click one for photos, location and weekly usage.",
    "前往審核 →": "Review now →", "系統管理員": "System Admin", "開始時間": "Start time", "結束時間": "End time", "搜尋借用紀錄": "Search bookings",
    "管院碩士生研究室": "CM Graduate Study Room", "默契咖啡": "Moqi Café",
    // 器材庫存、教室設備
    "這間教室可以借什麼": "What you can borrow here", "教室本身": "The room", "可線上申請借用（需管理員審核）": "Bookable online (needs admin approval)",
    "教室鑰匙": "Room key", "隨教室一起借，免另外申請數量": "Comes with the room", "隨教室借用": "Comes with the room", "借教室必附，已自動加入": "Always included with a room", "借教室一定會附鑰匙": "A room booking always includes its key",
    "器材剩餘數量暫時無法查詢": "Equipment availability can't be checked right now",
    "器材剩餘數量暫時無法查詢，送出時系統仍會檢查": "Equipment availability can't be checked right now; it'll be checked on submit",
    "這個時段已借完": "None left for this time", "已借完": "None left", "查詢器材剩餘數量…": "Checking equipment availability…",
    "器材庫存": "Equipment inventory", "剩餘數量為「現在」的狀況；已核准與借出中的借用會佔用庫存": "Availability is for right now; approved and borrowed bookings use up stock",
    "總數": "Total", "目前剩餘": "Available now", "開放借用": "Open for booking", "停止出借": "Withdrawn", "恢復出借": "Restore",
    "新增器材": "Add item", "新增器材名稱，例如 雷射筆": "New item name, e.g. laser pointer", "數量": "Quantity",
    "還沒有任何器材，請在下方新增": "No equipment yet. Add some below.", "請輸入器材名稱": "Enter an item name",
    "總數請輸入 0～999 的整數": "Enter a whole number from 0 to 999", "數量請輸入 0～999 的整數": "Enter a whole number from 0 to 999",
    "鑰匙跟著教室借用，不需要設定庫存": "Keys come with rooms and don't need stock", "找不到該器材": "Item not found",
    "教室鑰匙需搭配借用教室，僅借用物品時不能借鑰匙": "A room key needs a room booking; you can't borrow it on its own",
    "有借用紀錄的器材會保留紀錄，之後可以恢復出借。": "Items with booking history keep their records and can be restored later.",
    "設備（勾選常見項目，或在下方自行輸入，以頓號分隔）": "Amenities (tick common ones or type your own, separated by 、)",
    "投影筆": "Presenter", "筆電": "Laptop", "麥克風": "Microphone", "HDMI 轉接頭": "HDMI adapter", "延長線": "Extension cord", "雷射筆": "Laser pointer",
    "冷氣": "Air conditioning", "投影機": "Projector", "投影布幕": "Projection screen", "大型螢幕": "Large display", "互動觸控螢幕": "Interactive touchscreen",
    "白板": "Whiteboard", "黑板": "Blackboard", "音響": "Speakers", "講桌電腦": "Lectern PC", "視訊會議設備": "Video conferencing",
    "無線投影": "Wireless projection", "可移動桌椅": "Movable furniture", "插座": "Power outlets",
    // 驗證碼、選課人數上限、課表匯出（模組三 12/22 更新）
    "驗證碼": "Captcha", "看不清楚？換一張": "Can't read it? Get a new one", "圖片中的 4 個字": "The 4 characters in the image",
    "驗證碼圖片": "Captcha image", "驗證碼已過期，請輸入新的驗證碼": "The captcha expired. Enter the new one.",
    "驗證碼錯誤，請重新輸入": "Wrong captcha. Please try again.", "無法更換驗證碼，請重新整理頁面": "Couldn't get a new captcha. Refresh the page.",
    "選課人數上限": "Enrollment limit", "選課人數 / 上限": "Enrolled / limit", "Enrolled / 上限": "Enrolled / limit",
    "人數上限（不填則以教室容量為準）": "Enrollment limit (leave blank to use room capacity)", "不填則以教室容量為準": "Leave blank to use room capacity",
    "以教室容量為準": "Room capacity", "修改選課人數上限": "Change enrollment limit", "改上限": "Change limit", "沒有上限": "No limit", "未設定": "Not set",
    "如果超過排定教室的容量，實際上限會以教室容量為準。": "If it's more than the assigned room's capacity, the room capacity is used.",
    "選課人數上限請輸入 1～999 的整數": "Enter a whole number from 1 to 999 for the enrollment limit", "選課人數上限請輸入數字": "Enter a number for the enrollment limit",
    "只有已排定教室的課程開放選課；人數上限由老師設定，且不超過排定教室的容量。": "Only courses with an assigned room are open. The teacher sets the limit, up to the room's capacity.",
    "匯出行事曆": "Export calendar", "列印／存成 PDF": "Print / save as PDF", "匯出失敗": "Export failed",
    "列印目前顯示的這一週，也可以存成 PDF": "Print the week shown, or save it as a PDF",
    "下載 .ics 檔，可匯入 Google 日曆、Apple 行事曆或 Outlook": "Download an .ics file for Google Calendar, Apple Calendar or Outlook",
    "這一週沒有課程，請切換到有課的那一週再列印": "No classes this week. Switch to a week with classes to print.",
    "你還沒有選課，沒有課表可以匯出": "You haven't enrolled in any courses, so there's nothing to export",
    "已下載行事曆檔，可在 Google 日曆的「設定 → 匯入與匯出」匯入": "Calendar file downloaded. In Google Calendar, import it under Settings → Import & export.",
    "切換語言 / Switch language": "Switch language", "節次": "Period", "容量": "Capacity", "設定": "Set", "不限": "Any",
    // 取消申請、不開放／隱藏空間、教室編號搜尋（12/22）
    "教室編號": "Room number", "例如 12、457、B1": "e.g. 12, 457, B1", "不開放借用": "Not bookable", "已隱藏": "Hidden",
    "隱藏這個空間": "Hide this room", "取消勾選後，預約借用頁不會出現這間，也不能申請": "When unticked, the room won't appear on the booking page and can't be requested",
    "一般使用者看不到（列表、詳情、平面圖都不顯示），也不能借用；只有管理員看得到": "Regular users can't see it (not in the list, details or floor plan) or book it; only admins can",
    "取消申請": "Cancel requests", "申請取消": "Request cancellation", "取消申請中": "Cancellation requested", "取消申請審核中": "Cancellation under review",
    "撤回": "Withdraw", "同意取消": "Approve cancellation", "不同意": "Decline", "申請取消借用": "Request to cancel booking",
    "送出取消申請": "Send request", "取消原因（必填，管理員會看到）": "Reason (required; the admin will see it)",
    "活動取消": "Event cancelled", "時間更改": "Time changed", "改借其他教室": "Booking another room", "人數變動": "Headcount changed",
    "撤回取消申請": "Withdraw cancellation request", "保留申請": "Keep request", "同意取消借用": "Approve cancellation",
    "回覆（選填）": "Reply (optional)", "說明不同意的原因（必填，申請人會看到）": "Explain why (required; the requester will see it)",
    "已無法更改，請依原時段使用": "It can't be changed now; please use the original slot", "請先與管理員聯絡": "Please contact the admin first",
    "取消已核准的借用": "Cancel approved booking", "取消原因（選填）": "Reason (optional)",
    "已送出取消申請，請等待管理員處理": "Cancellation request sent; waiting for the admin", "已撤回取消申請": "Cancellation request withdrawn",
    "已同意取消": "Cancellation approved", "已回覆不同意取消": "Cancellation declined", "請填寫取消原因": "Enter a reason for cancelling",
    "已核准的借用要取消，請填寫取消原因": "To cancel an approved booking, enter a reason",
    "已經送出取消申請，請等待管理員處理": "You already sent a cancellation request; please wait for the admin",
    "沒有可撤回的取消申請（可能已被管理員處理，請重新整理）": "There's no request to withdraw (the admin may have handled it; refresh)",
    "這筆借用目前沒有待處理的取消申請，請重新整理": "This booking has no pending cancellation request; refresh",
    "不同意取消時，請填寫說明讓申請人知道原因": "When declining, explain why so the requester knows",
    "撤回後借用維持已核准。": "The booking stays approved after you withdraw.",
    "授課課表": "Teaching timetable", "只顯示你授課的課程，點選課程可查看詳細資訊。": "Shows only the courses you teach. Click one for details.",
    "這一週沒有你授課的課程": "You have no classes this week", "這一週沒有已選的課程": "You have no enrolled classes this week", "節": "Period", "時間": "Time", "待排定": "Unscheduled",
    // 逾時未還、單次停課（12/23）
    "你有逾時未還的借用，歸還前不能再申請": "You have an overdue booking. Return it before making a new request.",
    "請把鑰匙／器材交還管理員，管理員確認歸還後就能再申請。": "Return the key and equipment to the admin. You can book again once the return is confirmed.",
    "查看我的借用": "View my bookings",
    "停課（教室保留）": "Cancelled (room reserved)", "這堂課停課，教室仍保留、不開放借用": "This class is cancelled. The room stays reserved and can't be booked.",
    "停課": "Cancelled", "停課通知": "Cancelled classes", "停課（點選課程可停課或恢復）": "Cancelled (click a class to cancel or restore it)",
    "這次停課": "Cancel this class", "恢復上課": "Restore class", "這次上課": "This class", "確定停課": "Cancel class",
    "停課原因（選填，學生會看到）": "Reason (optional, students will see it)", "老師請假": "Teacher on leave", "校外參訪": "Field trip", "補假": "Public holiday",
    "只能調整自己的課程": "You can only change your own courses", "這次上課的日期已經過了，不能再調整": "This class has already passed and can't be changed",
    "停課原因不可超過 200 字": "The reason can't be longer than 200 characters",
    // 先前漏翻的介面文字
    "新增器材名稱": "New item name", "日期時段": "Date & time", "物品": "Items", "器材": "Equipment", "其他": "Other", "其他教室": "Other rooms",
    "沒有符合條件的紀錄": "No matching records", "沒有符合條件的課程": "No matching courses", "目前還沒有任何借用申請": "No booking requests yet",
    "你還沒有借用紀錄，從上方開始申請吧！": "You have no bookings yet. Start with the form above.", "不同意取消": "Decline cancellation",
    "確認已將鑰匙／器材交給借用人？": "Have you handed the key and equipment to the borrower?", "確認已收回鑰匙／器材？": "Have you received the key and equipment back?",
    "僅借用物品，不會佔用教室": "Equipment only; no room will be reserved", "目前沒有開放選課的課程": "No courses are open for enrollment",
    "請選擇教室": "Choose a room", "目前沒有需要排定的課程。": "No courses need scheduling right now.",
    "複製這間教室的網址": "Copy this room's link", "上一張": "Previous", "下一張": "Next", "360° 實景": "360° view", "人": "people",
    "國立暨南國際大學": "National Chi Nan University",
    // 星期
    "星期一": "Monday", "星期二": "Tuesday", "星期三": "Wednesday", "星期四": "Thursday", "星期五": "Friday", "星期六": "Saturday", "星期日": "Sunday",

    // 後端訊息（固定句）
    "僅管理員可以使用此功能": "Admins only", "僅管理員可以執行此操作": "Only admins can do this",
    "權限不足：僅管理員可執行此操作": "Permission denied: admins only", "權限不足：僅空間管理員可執行此操作": "Permission denied: space admins only",
    "權限不足：只能取消自己的預約": "Permission denied: you can only cancel your own bookings",
    "權限不足：僅學生可以選課": "Permission denied: only students can enroll",
    "權限不足：僅教師或管理員可登記課程": "Permission denied: only teachers or admins can register courses",
    "權限不足：只能查看自己課程的選課名單": "Permission denied: you can only view rosters for your own courses",
    "找不到該筆預約": "Booking not found", "找不到該空間": "Room not found", "找不到該教室": "Room not found", "找不到該課程": "Course not found",
    "找不到這間教室，可能已被管理員刪除，請重新整理頁面": "This room wasn't found; an admin may have deleted it. Refresh the page.",
    "這筆申請已經不是「待審核」狀態，可能已被處理，請重新整理": "This request is no longer pending; it may have been handled. Refresh the page.",
    "僅已核准的預約可註記借出（狀態可能已被更新，請重新整理）": "Only approved bookings can be marked as borrowed (the status may have changed; refresh)",
    "僅借出中的預約可確認歸還（狀態可能已被更新，請重新整理）": "Only borrowed bookings can be returned (the status may have changed; refresh)",
    "僅「待審核」或「已核准」的預約可以取消（狀態可能已被更新，請重新整理）": "Only pending or approved bookings can be cancelled (the status may have changed; refresh)",
    "此空間已有預約借用紀錄，無法刪除": "This room has bookings and can't be deleted", "空間編號與名稱不可空白": "Enter a room code and name",
    "此空間尚未上傳全景照片": "This room has no 360° photo", "無法讀取圖片，請上傳 JPG 或 PNG": "Can't read the image. Upload a JPG or PNG.",
    "檔案太大（上限 5MB），請先壓縮圖片或降低解析度後再上傳": "File too large (max 5 MB). Compress or resize the image first.",
    "此帳號仍有其他資料關聯，無法刪除，請改用「停用帳號」": "This account still has linked data and can't be deleted; disable it instead.",
    "第一志願為必填": "A 1st choice is required", "同一門課的教室志願不可重複": "Room preferences can't repeat", "志願中有不存在的教室": "A preferred room doesn't exist",
    "每週重複的課程請填寫重複結束日期": "Enter an end date for a weekly course", "每週重複的期間最長一年": "Weekly repeats can last up to one year",
    "重複結束日期不可早於第一次上課日期": "The repeat end date can't be before the first class",
    "請選擇授課老師": "Choose a teacher", "請選擇日期": "Choose a date", "請勾選上課節次": "Choose the periods", "請至少勾選一個節次": "Choose at least one period",
    "找不到該授課老師（必須是身分為教師的使用者）": "Teacher not found (must be a user with the Teacher role)",
    "開課系所不在系所清單中": "That department isn't on the list", "課程名稱不可超過 100 字": "Course names can't exceed 100 characters",
    "只能修改自己的課程": "You can only edit your own courses", "只能刪除自己的課程": "You can only delete your own courses",
    "上課時間必須對齊節次（例如 a 08:10、e 13:30 開始）": "Class times must line up with periods (e.g. a starts 08:10, e 13:30)",
    "請指定要加選的課程": "Choose a course to enroll in", "你沒有選這門課": "You're not enrolled in this course",
    "該時段已排定課程": "A course is already scheduled then", "查詢的日期範圍不正確": "The date range is invalid", "移動的天數過大": "Moved too many days",
    "請提供開始與結束時間": "Provide a start and end time", "未知的操作": "Unknown action", "未知的身分": "Unknown role", "無效操作": "Invalid action",
    "找不到目前登入的使用者，請重新登入": "Your account wasn't found. Please log in again.",

    // 學院、系所
    "人文學院": "College of Humanities", "科技學院": "College of Science and Technology", "教育學院": "College of Education",
    "水沙連學院": "Shui Sha Lian College", "護理暨健康福祉學院": "College of Nursing and Health Welfare",
    "通識教育中心": "Center for General Education", "體育組": "Physical Education Section",
    "國際企業學系": "Dept. of International Business Studies", "經濟學系": "Dept. of Economics", "資訊管理學系": "Dept. of Information Management",
    "財務金融學系": "Dept. of Banking and Finance", "觀光休閒與餐旅管理學系": "Dept. of Tourism, Leisure and Hospitality Management",
    "管理學院學士班": "Bachelor Program, College of Management", "中國語文學系": "Dept. of Chinese Language and Literature",
    "外國語文學系": "Dept. of Foreign Languages and Literature", "社會政策與社會工作學系": "Dept. of Social Policy and Social Work",
    "公共行政與政策學系": "Dept. of Public Policy and Administration", "歷史學系": "Dept. of History", "東南亞學系": "Dept. of Southeast Asian Studies",
    "土木工程學系": "Dept. of Civil Engineering", "資訊工程學系": "Dept. of Computer Science and Information Engineering",
    "電機工程學系": "Dept. of Electrical Engineering", "應用化學系": "Dept. of Applied Chemistry",
    "應用材料及光電工程學系": "Dept. of Applied Materials and Optoelectronic Engineering", "護理學系": "Dept. of Nursing",
    "國際文教與比較教育學系": "Dept. of International and Comparative Education", "教育政策與行政學系": "Dept. of Educational Policy and Administration",
    "諮商心理與人力資源發展學系": "Dept. of Counseling Psychology and Human Resource Development"
  };

  // 片語（句子的一部分），用在含變數的訊息；由長到短替換
  const P = {
    "已有核准的借用": "already has an approved booking", "請改選其他時段": "please choose another time",
    "可借用時段為": "Bookable hours are", "最遠只能預約": "You can book at most", "天內的日期": "days ahead",
    "不支援的借用物品": "Unsupported item", "不認得的節次": "Unknown period", "無法核准": "Can't approve", "已核准給": "is approved for",
    "該教室在此時段已被佔用": "The room is taken at that time", "該時段已排定課程": "A course is already scheduled then",
    "空間編號": "Room code", "已存在": "already exists", "志願最多": "Up to", "尚未排定教室，暫不開放選課": "has no room yet and isn't open",
    "已結束，無法加選": "has ended and can't be joined", "你已經選過": "You already enrolled in", "無法加選": "Can't enroll in",
    "借用申請已送出": "Booking request submitted", "請等待管理員審核": "please wait for admin review",
    "你已經送出過相同的申請": "You already sent the same request", "確定要再送一次嗎？": "Send it again?",
    "核准後，同一教室、時間重疊的其他待審核申請會自動退件。": "Once approved, other pending requests for this room and time are rejected automatically.",
    "筆同時段的申請": "other request(s) for this slot", "，並自動退件": ", and automatically rejected",
    "系統自動退件：此時段已核准給其他申請": "Rejected automatically: this slot was approved for another request",
    "並自動退件": "auto-rejected", "已額滿": "is full",
    "這個時段已有": "This slot already has", "筆待審核申請；管理員核准其中一筆後，其他申請會自動退件": "pending request(s); approving one rejects the others",
    "你已經借到這個時段了": "you already have this slot", "已被其他人借用": "is booked by someone else",
    "有課程「": "has the course “", "」，這個時段無法借用": "”, so this slot can't be booked",
    "無法查詢使用狀況": "Couldn't check availability", "），送出時系統仍會再檢查一次": "); it will be checked again on submit",
    "目前可以借用": "is available", "有借用": "has a booking", "筆預約": "booking(s)", "筆・課程": "booking(s) · courses",
    "你有": "You have", "筆申請審核中": "request(s) pending", "筆即將到來的借用": "upcoming booking(s)",
    "筆借用待審核": "booking(s) to review", "筆借出中待歸還": "item(s) out on loan", "個帳號待審核": "account(s) to review",
    "，歡迎回來": ", welcome back", "確定要取消": "Cancel", "確定要刪除「": "Delete “", "確定要刪除帳號「": "Delete account “",
    "確定要刪除課程「": "Delete course “", "確定要退選「": "Drop “", "」？此動作無法復原。": "”? This can't be undone.", "」嗎？": "”?", "嗎？": "?",
    "將一併刪除：": "This also deletes:", "筆借用紀錄": "booking(s)", "門課程（含志願與選課名單）": "course(s) (with preferences and rosters)",
    "已刪除課程「": "Deleted course “", "已加選「": "Enrolled in “", "已退選「": "Dropped “", "已取消「": "Cancelled “", "已確認「": "Acknowledged “",
    "已將「": "Moved “", "」排定教室": "” assigned a room", "」的排定": "” assignment", "」的異動": "” change", "」時間衝突": "” time conflict",
    "找不到空間「": "Room not found: “", "自動排定結果：成功": "Auto-assign result: scheduled", "門、無法排定": "course(s), couldn't schedule",
    "門已選課程有異動、教室待排定或時間衝突（已用橘色底標示），請確認是否需要退選。": "of your courses changed, lack a room or clash (highlighted in orange). Check whether to drop them.",
    "門已選課程有異動，請確認是否需要退選": "of your courses changed. Check whether to drop them.", "以下": "The following",
    "與已選的「": "Clashes with “", "仍要強制指定這間教室嗎？（之後會列在衝突清單中）": "Assign this room anyway? (It'll appear in the conflict list.)",
    "」是每週重複的課程，整個系列都會一起調整：": "” repeats weekly; the whole series will change:", "確定要修改嗎？": "Save the change?",
    "編輯課程 #": "Edit course #", "第一志願：": "1st choice:", "志願：": "Preferences:", "老師：": "Teacher:", "授課老師：": "Teacher:", "課程：": "Course:",
    "教室：": "Room:", "選課人數：": "Enrolled:", "選課名單：": "Roster:", "意見：": "Note:", "編號": "Code", "更新於": "Updated",
    "狀態更新：": "Updated:", "載入失敗：": "Failed to load:", "人（教室待排定）": "(room pending)", "門課・共列出": "course(s) · listed",
    "上課中・": "In class · ", "借用中・至": "Booked · until", "空閒・": "Free · ", "・至": "· until", "今日": "Today", "堂課": "class(es)",
    "張照片": "photos", "第一志願": "1st choice", "已排定（顯示排定教室）": "Scheduled (assigned room shown)", "待排定（顯示第一志願）": "Unscheduled (1st choice shown)",
    "時間衝突（教室／老師／借用重疊）": "Conflicts (room / teacher / booking overlap)", "已排課": "Scheduled", "進行中": "Ongoing",
    "這次上課）": "this class)", "已排定課程": "Scheduled course", "系統發生錯誤": "Something went wrong", "的使用狀況…": "availability…",
    "空間管理員": "Space admin", "其他使用者": "Another user", "今天": "today",
    "總共只有": "only has", "個，請減少數量": "in total; please request fewer", "個可借（你申請": "available (you asked for",
    "個），請減少數量或改選其他時段": "); request fewer or choose another time", "只剩": "has only", "的數量需介於": "quantity must be",
    "在這個時段已經借完了，請取消勾選或改選其他時段": "is fully booked for this time; untick it or choose another time",
    "在這個時段只剩": "has only", "器材數量為": "Equipment counts for", "的剩餘量": "", "剩餘數量：": "Availability:",
    "已儲存「": "Saved “", "已新增「": "Added “", "已刪除「": "Deleted “", "」已停止出借": "” withdrawn", "器材「": "Item “", "」已存在": "” already exists",
    "確定要讓「": "Withdraw “", "」停止出借嗎？": "” from lending?", "已儲存；注意目前有": "Saved. Note:", "個外借中，超過新的總數": "are out on loan, more than the new total",
    "（另有": "(plus", "取消原因：": "Reason for cancelling:", "管理員回覆：": "Admin reply:", "筆取消申請": "cancellation request(s)", "另有": "plus",
    "（另有": "(plus", "刪除器材": "Delete item", "這項器材沒有任何借用紀錄，刪除後無法復原。": "This item has no booking history. Deleting it can't be undone.",
    "這項器材有借用紀錄，紀錄會保留，之後可以按「恢復出借」再開放。": "This item has booking history. The records are kept, and you can restore it later.", "」停止出借嗎？": "” from lending?", "取消原因：": "Reason for cancelling:", "管理員回覆：": "Admin reply:", "筆取消申請": "cancellation request(s)", "另有": "plus",
    "這筆借用已經核准，取消需要管理員同意。送出後在管理員處理前，借用仍然有效。": "This booking is approved, so cancelling needs the admin's OK. It stays valid until the admin responds.",
    "管理員可以直接取消，原因會顯示給申請人。": "Admins can cancel directly; the reason is shown to the requester.", "不開放借用，請選擇其他教室": "can't be booked; choose another room", "選課人數上限需介於 1～": "The enrollment limit must be 1–", "，留空則以教室容量為準": "; leave blank to use room capacity",
    "人選課，上限不能低於": "enrolled; the limit can't be lower than", "目前已有": "There are already", "人，教室只能坐": "but the room only seats",
    "」的選課人數上限": "” enrollment limit", "已更新「": "Updated “", "登入失敗次數過多，請": "Too many failed attempts. Try again in", "分鐘後再試": "minute(s)", "個待審核）": "pending)",
    "財金系": "Finance Dept.", "經濟系": "Economics Dept.", "觀餐系": "Tourism Dept.", "資管系": "IM Dept.", "國企系": "IB Dept.", "管院": "CM", "管理學院": "College of Management", "我的帳號": "My account"
  };

  const WD = { "日": "Sun", "一": "Mon", "二": "Tue", "三": "Wed", "四": "Thu", "五": "Fri", "六": "Sat" };
  // 逾時多久、日期後面的星期、停課原因（常用選項才翻，自己輸入的原因照原文顯示）
  const UNIT = { "分鐘": "min", "小時": "hr", "天": "day" };
  const late = (s) => s.replace(/(\d+) (分鐘|小時|天)/, (m, n, u) => `${n} ${UNIT[u]}${u === "天" && n !== "1" ? "s" : ""}`);
  const wday = (s) => s.replace(/（([日一二三四五六])）/, (m, d) => ` (${WD[d]}) `).replace(/（/g, " (").replace(/）/g, ")");
  const why = (s) => (D[s] !== undefined ? D[s] : s);
  const PATTERNS = [
    // 逾時未還
    [/^你有 (\d+) 筆借用逾時未還，歸還前不能再申請新的借用。$/, (m, n) => `You have ${n} overdue booking${n === "1" ? "" : "s"}. Return ${n === "1" ? "it" : "them"} before making a new request.`],
    [/^#(\d+) (.+?)\s(\d{4}-\d\d-\d\d) (\d\d:\d\d) 到期，已逾時 (.+)$/, (m, id, room, d, t, l) => `#${id} ${why(room)}, due ${d} ${t}, overdue by ${late(l)}`],
    [/^你有 (\d+) 筆逾時未還的借用（#(\d+) (.+?)，(\S+) (\S+) 到期），請先歸還，管理員確認後就能再申請$/, (m, n, id, room, d, t) => `You have ${n} overdue booking${n === "1" ? "" : "s"} (#${id} ${why(room)}, due ${d} ${t}). Return ${n === "1" ? "it" : "them"} first; you can book again once the admin confirms.`],
    [/^已逾時 (.+)$/, (m, l) => `Overdue by ${late(l)}`],
    [/^逾時 (.+)歸還$/, (m, l) => `Returned ${late(l)} late`],
    [/^(\d+) 筆逾時未還$/, (m, n) => `${n} overdue`],
    [/^借出 ([\d\/: ]+)(?:・歸還 ([\d\/: ]+))?$/, (m, a, b) => `Lent ${a}${b ? ` · Returned ${b}` : ""}`],
    [/^歸還 ([\d\/: ]+)$/, (m, b) => `Returned ${b}`],
    // 選單上的待審核提示
    [/^(\d+) 筆待審核申請(?:、(\d+) 筆取消申請)?$/, (m, a, b) => `${a} pending request${a === "1" ? "" : "s"}${b ? `, ${b} cancellation request${b === "1" ? "" : "s"}` : ""}`],
    [/^(\d+) 筆取消申請$/, (m, b) => `${b} cancellation request${b === "1" ? "" : "s"}`],
    // 單次停課
    [/^停課・([\s\S]*)・教室保留至 (\d\d:\d\d)$/, (m, c, t) => `Cancelled · ${c} · room reserved until ${t}`],
    [/^(\d\d:\d\d)–(\d\d:\d\d) 的課程「([\s\S]+)」停課，但教室仍保留，這個時段無法借用$/, (m, a, b, c) => `${a}–${b}: “${c}” is cancelled, but the room stays reserved, so this slot can't be booked`],
    [/^(\d\d:\d\d–\d\d:\d\d) 停課・([\s\S]+)$/, (m, t, c) => `${t} Cancelled · ${c}`],
    [/^(\d\d:\d\d–\d\d:\d\d) ([\s\S]+) 停課$/, (m, t, c) => `${t} ${c} (cancelled)`],
    [/^停課：([\s\S]+)$/, (m, r) => `Cancelled: ${why(r)}`],
    [/^(\d{4}-\d\d-\d\d) 停課(?:：([\s\S]+))?$/, (m, d, r) => `${d} cancelled${r ? `: ${why(r)}` : ""}`],
    [/^「([\s\S]+)」\n(.+)\n\n只有這一次停課，其他週照常上課。教室會保留，選課的學生會在課表上看到。$/, (m, c, w) => `“${c}”\n${wday(w)}\n\nOnly this class is cancelled; other weeks go ahead as usual. The room stays reserved, and enrolled students will see it on their timetable.`],
    [/^「([\s\S]+)」\n(.+)\n\n確定要恢復這次上課嗎？$/, (m, c, w) => `“${c}”\n${wday(w)}\n\nRestore this class?`],
    [/^已停課：(.+) (\d{4}-\d\d-\d\d)$/, (m, c, d) => `Class cancelled: ${c} ${d}`],
    [/^已恢復上課：(.+) (\d{4}-\d\d-\d\d)$/, (m, c, d) => `Class restored: ${c} ${d}`],
    [/^「(.+)」在 (\S+) 沒有上課，請重新整理$/, (m, c, d) => `“${c}” has no class on ${d}. Refresh the page.`],
    [/^共 (\d+) 個空間$/, (m, n) => `${n} rooms`],
    [/剩 (\d+) \/ (\d+)/g, (m, a, b) => `${a} of ${b} left`],
    [/(\d+) 個待審核/g, (m, n) => `${n} pending`],
    [/^(\d+) 人$/, (m, n) => `${n} people`],
    [/^(\d+) 張照片$/, (m, n) => `${n} photos`],
    [/^今日 (\d+) 堂課$/, (m, n) => `${n} class${n === "1" ? "" : "es"} today`],
    [/^(\d+) \/ (\d+) 人$/, (m, a, b) => `${a} / ${b}`],
    [/每週([日一二三四五六])/g, (m, d) => `Every ${WD[d]}`],
    [/週([日一二三四五六])/g, (m, d) => WD[d]],
    [/(\d+) 門(?!課)/g, (m, n) => `${n}`],
    [/（([日一二三四五六])）/g, (m, d) => ` (${WD[d]})`],
    [/星期([日一二三四五六])/g, (m, d) => WD[d]],
    [/(上午|下午)\s?(\d{1,2}):(\d{2})/g, (m, ap, h, mi) => `${h}:${mi} ${ap === "上午" ? "AM" : "PM"}`],
    [/\((\d+)\s?人\)/g, (m, n) => `(${n} seats)`],
    [/(\d+)\s?人(?![數員])/g, (m, n) => `${n} people`],
    [/(\d{4})\s?年\s?(\d{1,2})\s?月/g, (m, y, mo) => `${y}/${mo}`],
    [/(\d{1,2})\s?月\s?(\d{1,2})\s?日/g, (m, mo, d) => `${mo}/${d}`],
    [/第 (\d+) 張/g, (m, n) => `Photo ${n}`],
    [/第\s?(\d+)\s?志願/g, (m, n) => `choice ${n}`],
    [/第\s?(\d+)\s?週/g, (m, n) => `Week ${n}`]
  ];

  const hasCJK = /[\u3400-\u9fff]/;
  const PHRASES = Object.keys(Object.assign({}, D, P))
    .filter((k) => k.length >= 2 && !/^[日一二三四五六]$/.test(k))
    .sort((a, b) => b.length - a.length);
  const ALL = Object.assign({}, D, P);
  const cache = new Map();

  function punct(s) {
    return s.replace(/「/g, "“").replace(/」/g, "”").replace(/，/g, ", ").replace(/。/g, ". ").replace(/：/g, ": ")
      .replace(/；/g, "; ").replace(/、/g, ", ").replace(/！/g, "! ").replace(/？/g, "? ").replace(/（/g, " (").replace(/）/g, ")")
      .replace(/・/g, " · ").replace(/｜/g, " | ").replace(/～/g, "–").replace(/ {2,}/g, " ").replace(/\( /g, "(").replace(/ ([,.:;)?!])/g, "$1").replace(/“\s+/g, "“").replace(/\s+”/g, "”").trim();
  }

  function tr(text) {
    if (!text || !hasCJK.test(text)) return text;
    if (cache.has(text)) return cache.get(text);
    const lead = text.match(/^\s*/)[0], tail = text.match(/\s*$/)[0];
    let s = text.trim(), out = null;
    if (D[s] !== undefined) out = D[s];
    if (out === null) {
      for (const [re, fn] of PATTERNS) {
        if (re.global) continue;
        if (re.test(s)) { out = s.replace(re, fn); break; }
      }
    }
    if (out === null) {
      let t = s;
      for (const [re, fn] of PATTERNS) if (re.global) t = t.replace(re, fn);
      for (const k of PHRASES) {
        if (t.indexOf(k) !== -1) {
          const v = ALL[k];
          t = t.split(k).join(" " + v + " ");
        }
      }
      out = t !== s ? punct(t) : s;
    }
    const r = lead + out + tail;
    cache.set(text, r);
    return r;
  }
  window.t = tr;

  const SKIP = { SCRIPT: 1, STYLE: 1, TEXTAREA: 1, NOSCRIPT: 1, CODE: 1 };
  const ATTRS = ["placeholder", "title", "aria-label", "data-fail", "alt", "data-title", "data-ok", "data-confirm"];

  function doAttrs(el) {
    for (const a of ATTRS) {
      const v = el.getAttribute && el.getAttribute(a);
      if (v && hasCJK.test(v)) { const n = tr(v); if (n !== v) el.setAttribute(a, n); }
    }
    if (el.tagName === "INPUT" && (el.type === "submit" || el.type === "button") && hasCJK.test(el.value)) el.value = tr(el.value);
  }

  function walk(root) {
    if (!root) return;
    if (root.nodeType === 3) {
      const p = root.parentNode;
      if (p && !SKIP[p.nodeName] && !(p.closest && p.closest("[data-no-i18n],[contenteditable=true]"))) {
        const v = root.nodeValue; if (hasCJK.test(v)) { const n = tr(v); if (n !== v) root.nodeValue = n; }
      }
      return;
    }
    if (root.nodeType !== 1 || SKIP[root.nodeName]) return;
    if (root.hasAttribute("data-no-i18n")) return;
    doAttrs(root);
    const els = root.querySelectorAll("*");
    for (const el of els) doAttrs(el);
    const tw = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
    const nodes = []; let n;
    while ((n = tw.nextNode())) nodes.push(n);
    for (const t of nodes) walk(t);
  }

  function run() {
    if (hasCJK.test(document.title)) document.title = tr(document.title);
    walk(document.body);
    document.documentElement.classList.remove("i18n-pending");
    new MutationObserver((muts) => {
      for (const m of muts) {
        if (m.type === "characterData") walk(m.target);
        else if (m.type === "attributes") doAttrs(m.target);
        else for (const node of m.addedNodes) walk(node);
      }
    }).observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATTRS });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", run);
  else run();
})();
