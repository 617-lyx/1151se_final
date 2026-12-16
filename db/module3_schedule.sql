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
