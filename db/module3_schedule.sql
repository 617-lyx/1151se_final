-- 模組三（志願排課）資料表
-- 伺服器啟動時會由 app/schedule.py 的 ensure_schema() 自動執行（可重複執行），這裡留一份給組員參考
-- 只「新增」本模組自己的資料表，不更動 users / rooms / bookings / booking_items

-- 課程（一筆 = 一門課的上課時段）
--   repeat_weekly = false：單次課程，只在 course_date 當天上課
--   repeat_weekly = true ：每週重複，從 course_date 起每 7 天上一次，直到 repeat_until（含）
CREATE TABLE IF NOT EXISTS courses (
    id               SERIAL PRIMARY KEY,
    teacher_id       INT NOT NULL REFERENCES users(id),
    course_name      VARCHAR(100) NOT NULL,
    course_date      DATE NOT NULL,
    start_time       TIME NOT NULL,
    end_time         TIME NOT NULL,
    repeat_weekly    BOOLEAN NOT NULL DEFAULT false,
    repeat_until     DATE,
    note             TEXT,
    status           VARCHAR(20) NOT NULL DEFAULT 'pending',        -- pending / assigned / unassignable
    assigned_room_id INT REFERENCES rooms(id) ON DELETE SET NULL,   -- 排定教室（可為空）
    assigned_rank    SMALLINT,                                      -- 排到第幾志願；管理員指定志願外教室時為 NULL
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT courses_time_chk   CHECK (end_time > start_time),
    CONSTRAINT courses_status_chk CHECK (status IN ('pending', 'assigned', 'unassignable')),
    CONSTRAINT courses_repeat_chk CHECK (
        (repeat_weekly AND repeat_until IS NOT NULL AND repeat_until >= course_date)
        OR (NOT repeat_weekly AND repeat_until IS NULL)
    )
);

-- 教室志願（獨立資料表，志願數量之後可擴充）
CREATE TABLE IF NOT EXISTS course_preferences (
    course_id INT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    rank      SMALLINT NOT NULL CHECK (rank >= 1),
    room_id   INT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
    PRIMARY KEY (course_id, rank),
    UNIQUE (course_id, room_id)      -- 同一門課的志願不可重複
);

CREATE INDEX IF NOT EXISTS idx_courses_date      ON courses (course_date);
CREATE INDEX IF NOT EXISTS idx_courses_room_date ON courses (assigned_room_id, course_date);
CREATE INDEX IF NOT EXISTS idx_courses_teacher   ON courses (teacher_id);

-- 學生選課（一筆 = 一位學生選了一門課）
--   只有已排定教室（status = 'assigned'）的課程可以加選；人數上限 = course_limits 與排定教室 rooms.capacity 取較小者（都沒有 = 不限）
--   snap_* 為加選當下的課程時間與教室快照：課程之後被改時間／換教室時，與目前值比對即可標示「此課程已異動」
--   （學生按「我知道了」會把快照更新為目前的值）；課程異動時不會自動退選
CREATE TABLE IF NOT EXISTS course_enrollments (
    id                SERIAL PRIMARY KEY,
    course_id         INT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,   -- 課程刪除 → 選課紀錄一併刪除
    student_id        INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    snap_course_date  DATE NOT NULL,
    snap_repeat_until DATE,
    snap_start_time   TIME NOT NULL,
    snap_end_time     TIME NOT NULL,
    snap_room_id      INT,                                                     -- 不設外鍵，教室被刪除也不影響選課紀錄
    CONSTRAINT course_enrollments_uniq UNIQUE (course_id, student_id)        -- 同一門課不可重複選
);

CREATE INDEX IF NOT EXISTS idx_enroll_student ON course_enrollments (student_id);

-- 開課系所：一門課一個系所（系所清單寫在 app/schedule.py 的 DEPARTMENTS），課程刪除時一併刪除
CREATE TABLE IF NOT EXISTS course_departments (
    course_id  INT PRIMARY KEY REFERENCES courses(id) ON DELETE CASCADE,
    department VARCHAR(60) NOT NULL
);

-- 選課人數上限：老師自訂；實際上限 = 此上限與排定教室容量取較小者。沒有資料 = 以教室容量為準
CREATE TABLE IF NOT EXISTS course_limits (
    course_id    INT PRIMARY KEY REFERENCES courses(id) ON DELETE CASCADE,
    max_students INT NOT NULL CHECK (max_students >= 1)
);

-- 單次停課：某門課的某一次上課（class_date）停課；教室仍保留，刪除該筆 = 恢復上課
CREATE TABLE IF NOT EXISTS course_cancellations (
    course_id    INT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    class_date   DATE NOT NULL,
    reason       VARCHAR(200),
    cancelled_by INT REFERENCES users(id) ON DELETE SET NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (course_id, class_date)
);
