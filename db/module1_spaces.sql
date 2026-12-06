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

CREATE TABLE IF NOT EXISTS room_panoramas (
    room_id    INT PRIMARY KEY REFERENCES rooms(id) ON DELETE CASCADE,
    mime       VARCHAR(50) NOT NULL,
    image      BYTEA NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
