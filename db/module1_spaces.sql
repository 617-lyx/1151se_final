-- 模組一（管院空間查詢）資料表擴充
-- 伺服器啟動時會由 app/spaces.py 的 ensure_schema() 自動執行，這裡留一份給組員參考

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

CREATE TABLE IF NOT EXISTS spaces_migrations (
    name   VARCHAR(100) PRIMARY KEY,
    ran_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS room_panoramas (
    room_id    INT PRIMARY KEY REFERENCES rooms(id) ON DELETE CASCADE,
    mime       VARCHAR(50) NOT NULL,
    image      BYTEA NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 一次性資料調整（20261217_official_plan）由 app/spaces.py 執行：
--   刪除非管院空間、名稱「國企系」改為「管院」、套用官方樓層導覽圖的教室位置
-- 一次性資料調整（20261218_remove_5f）：刪除管院 5 樓空間（管5003~5119）
