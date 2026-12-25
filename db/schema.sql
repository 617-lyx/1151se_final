-- 管院空間與教學資源整合系統：完整資料庫結構（PostgreSQL）
-- 由各模組 ensure_schema() 建好的資料庫匯出整理，與程式實際使用的結構一致。
-- 可重複執行（CREATE ... IF NOT EXISTS）。只建立結構，不含資料；
-- 預設教室、器材與 admin 帳號請依 README「資料庫設定」執行 db/init.sql 並啟動伺服器後自動建立。

-- 共用：帳號（app/auth.py）。三個模組共用；password_hash 為 PBKDF2-SHA256 加鹽雜湊，status 為審核狀態
CREATE TABLE IF NOT EXISTS users (
    id                   SERIAL,
    name                 VARCHAR(100) NOT NULL,
    role                 VARCHAR(20) NOT NULL DEFAULT 'user',
    username             VARCHAR(30),
    password_hash        TEXT,
    email                VARCHAR(120),
    status               VARCHAR(20) NOT NULL DEFAULT 'approved',
    review_note          TEXT,
    reviewed_at          TIMESTAMPTZ,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (id)
);
CREATE UNIQUE INDEX IF NOT EXISTS users_username_key ON users (lower(username));

-- 模組一：管院空間（app/spaces.py）。模組二借用、模組三排課都引用這張表
CREATE TABLE IF NOT EXISTS rooms (
    id                   SERIAL,
    room_code            VARCHAR(30) NOT NULL,
    name                 VARCHAR(100) NOT NULL,
    building             VARCHAR(30),
    floor                VARCHAR(10),
    room_type            VARCHAR(50),
    capacity             INT,
    equipment            TEXT,
    description          TEXT,
    map_x                REAL,
    map_y                REAL,
    map_w                REAL,
    map_h                REAL,
    bookable             BOOLEAN NOT NULL DEFAULT true,
    hidden               BOOLEAN NOT NULL DEFAULT false,
    PRIMARY KEY (id),
    UNIQUE (room_code)
);

-- 模組二：空間與器材借用申請（app/booking.py）。room_id 為空代表只借器材
CREATE TABLE IF NOT EXISTS bookings (
    id                   SERIAL,
    room_id              INT,
    user_id              INT NOT NULL,
    booking_date         DATE NOT NULL,
    start_time           TIME NOT NULL,
    end_time             TIME NOT NULL,
    status               VARCHAR(20) NOT NULL DEFAULT 'pending',
    review_comment       TEXT,
    cancel_reason        TEXT,
    cancel_requested_at  TIMESTAMPTZ,
    cancel_reply         TEXT,
    borrowed_at          TIMESTAMPTZ,
    returned_at          TIMESTAMPTZ,
    PRIMARY KEY (id),
    FOREIGN KEY (room_id) REFERENCES rooms(id),
    FOREIGN KEY (user_id) REFERENCES users(id)
);

-- 模組二：每筆借用的器材與數量
CREATE TABLE IF NOT EXISTS booking_items (
    id                   SERIAL,
    booking_id           INT NOT NULL,
    item_name            VARCHAR(80) NOT NULL,
    quantity             INT NOT NULL DEFAULT 1,
    PRIMARY KEY (id),
    FOREIGN KEY (booking_id) REFERENCES bookings(id) ON DELETE CASCADE
);

-- 模組二：器材庫存總量，管理員可調整
CREATE TABLE IF NOT EXISTS equipment (
    name                 VARCHAR(50) NOT NULL,
    total                INT NOT NULL,
    sort_order           INT NOT NULL DEFAULT 0,
    active               BOOLEAN NOT NULL DEFAULT true,
    note                 TEXT,
    PRIMARY KEY (name),
    CHECK ((total >= 0))
);

-- 模組一：教室 360° 全景照片（圖片直接存在資料庫，每張上限 5MB）
CREATE TABLE IF NOT EXISTS room_panoramas (
    room_id              INT NOT NULL,
    mime                 VARCHAR(50) NOT NULL,
    image                BYTEA NOT NULL,
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (room_id),
    FOREIGN KEY (room_id) REFERENCES rooms(id) ON DELETE CASCADE
);

-- 模組一：記錄已執行過的教室資料更新（避免重複執行）
CREATE TABLE IF NOT EXISTS spaces_migrations (
    name                 VARCHAR(100) NOT NULL,
    ran_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (name)
);

-- 模組三：課程與排定結果（app/schedule.py）。status：pending 待排定 / assigned 已排定 / unassignable 無法排定
CREATE TABLE IF NOT EXISTS courses (
    id                   SERIAL,
    teacher_id           INT NOT NULL,
    course_name          VARCHAR(100) NOT NULL,
    course_date          DATE NOT NULL,
    start_time           TIME NOT NULL,
    end_time             TIME NOT NULL,
    repeat_weekly        BOOLEAN NOT NULL DEFAULT false,
    repeat_until         DATE,
    note                 TEXT,
    status               VARCHAR(20) NOT NULL DEFAULT 'pending',
    assigned_room_id     INT,
    assigned_rank        SMALLINT,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (id),
    FOREIGN KEY (assigned_room_id) REFERENCES rooms(id) ON DELETE SET NULL,
    FOREIGN KEY (teacher_id) REFERENCES users(id),
    CONSTRAINT courses_repeat_chk CHECK (((repeat_weekly AND (repeat_until IS NOT NULL) AND (repeat_until >= course_date)) OR ((NOT repeat_weekly) AND (repeat_until IS NULL)))),
    CONSTRAINT courses_status_chk CHECK (status IN ('pending', 'assigned', 'unassignable')),
    CONSTRAINT courses_time_chk CHECK ((end_time > start_time))
);
CREATE INDEX IF NOT EXISTS idx_courses_date ON courses (course_date);
CREATE INDEX IF NOT EXISTS idx_courses_room_date ON courses (assigned_room_id, course_date);
CREATE INDEX IF NOT EXISTS idx_courses_teacher ON courses (teacher_id);

-- 模組三：教室志願（rank 1 = 第一志願）
CREATE TABLE IF NOT EXISTS course_preferences (
    course_id            INT NOT NULL,
    rank                 SMALLINT NOT NULL,
    room_id              INT NOT NULL,
    PRIMARY KEY (course_id, rank),
    UNIQUE (course_id, room_id),
    FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE CASCADE,
    FOREIGN KEY (room_id) REFERENCES rooms(id) ON DELETE CASCADE,
    CHECK ((rank >= 1))
);

-- 模組三：學生選課；snap_* 為加選當下的時間與教室，用來判斷課程是否異動
CREATE TABLE IF NOT EXISTS course_enrollments (
    id                   SERIAL,
    course_id            INT NOT NULL,
    student_id           INT NOT NULL,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    snap_course_date     DATE NOT NULL,
    snap_repeat_until    DATE,
    snap_start_time      TIME NOT NULL,
    snap_end_time        TIME NOT NULL,
    snap_room_id         INT,
    PRIMARY KEY (id),
    CONSTRAINT course_enrollments_uniq UNIQUE (course_id, student_id),
    FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE CASCADE,
    FOREIGN KEY (student_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_enroll_student ON course_enrollments (student_id);

-- 模組三：開課系所
CREATE TABLE IF NOT EXISTS course_departments (
    course_id            INT NOT NULL,
    department           VARCHAR(60) NOT NULL,
    PRIMARY KEY (course_id),
    FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE CASCADE
);

-- 模組三：老師設定的選課人數上限（沒有資料 = 以教室容量為準）
CREATE TABLE IF NOT EXISTS course_limits (
    course_id            INT NOT NULL,
    max_students         INT NOT NULL,
    PRIMARY KEY (course_id),
    FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE CASCADE,
    CHECK ((max_students >= 1))
);

-- 模組三：單次停課（刪除該筆 = 恢復上課）
CREATE TABLE IF NOT EXISTS course_cancellations (
    course_id            INT NOT NULL,
    class_date           DATE NOT NULL,
    reason               VARCHAR(200),
    cancelled_by         INT,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (course_id, class_date),
    FOREIGN KEY (cancelled_by) REFERENCES users(id) ON DELETE SET NULL,
    FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE CASCADE
);
