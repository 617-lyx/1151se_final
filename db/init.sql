CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    role VARCHAR(20) NOT NULL DEFAULT 'user'
);

CREATE TABLE IF NOT EXISTS rooms (
    id SERIAL PRIMARY KEY,
    room_code VARCHAR(30) UNIQUE NOT NULL,
    name VARCHAR(100) NOT NULL
);

CREATE TABLE IF NOT EXISTS bookings (
    id SERIAL PRIMARY KEY,
    room_id INT NOT NULL REFERENCES rooms(id),
    user_id INT NOT NULL REFERENCES users(id),
    booking_date DATE NOT NULL,
    start_time TIME NOT NULL,
    end_time TIME NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    review_comment TEXT
);

CREATE TABLE IF NOT EXISTS booking_items (
    id SERIAL PRIMARY KEY,
    booking_id INT NOT NULL REFERENCES bookings(id) ON DELETE CASCADE,
    item_name VARCHAR(80) NOT NULL
);

INSERT INTO users (name, role) VALUES ('測試學生', 'user'), ('空間管理員', 'admin')
ON CONFLICT DO NOTHING;

INSERT INTO rooms (room_code, name) VALUES
    ('管5003~5119', '教師研究室'),
    ('管457', '一般教室 (60人)'),
    ('管451', '研討室 (20人)'),
    ('管443', '一般教室 (50人)'),
    ('管432', '國企系會議室 (20人)'),
    ('管431', '國企系辦公室 / 系辦'),
    ('管429', '國企系主任辦公室'),
    ('管428', '國企系學會辦公室 / 會辦'),
    ('管427', '會議室 (40人)'),
    ('管406', '國企系碩士生研究室(2)'),
    ('管405', '國企系碩士生研究室(1)'),
    ('管371', '會議廳 (250人)'),
    ('管352', '默契咖啡 (42人)'),
    ('管350', '國企系研討室 (20人)'),
    ('管331', '一般教室 (100人)'),
    ('管329', '一般教室 (60人)'),
    ('管328', '觀餐系研討室 (20人)'),
    ('管320', '經濟系研討室 (15人)'),
    ('管316', '經濟系會議室 (10人)'),
    ('管312', '一般教室 (40人)'),
    ('管305', '一般教室 (30人)'),
    ('管268', '會議廳 (270人)'),
    ('管260', '會議廳 (120人)'),
    ('管255', '會議室 (30人)'),
    ('管241', '個案階梯教室 (100人)'),
    ('管228', '個案階梯教室 (80人)'),
    ('管226', '個案階梯教室 (80人)'),
    ('管217', '財金系研討室 (20人)'),
    ('管215', '個案階梯教室 (100人)'),
    ('管213', '個案教室 (50人)'),
    ('管212', '一般教室 (40人)'),
    ('管210', '一般教室 (40人)'),
    ('管207', '一般教室 (40人)'),
    ('管206', '一般教室 (40人)'),
    ('管204', '一般教室 (40人)'),
    ('管203', '一般教室 (40人)'),
    ('管115', '一般教室 (50人)'),
    ('管113', '一般教室 (50人)'),
    ('管112', '一般教室 (50人)'),
    ('管B15', '未來教室 (40人)'),
    ('管B11', '一般教室 (100人)'),
    ('教A301', '一般教室 (90人)'),
    ('教A100', '一般教室 (200人)'),
    ('教A001', '一般教室 (120人)'),
    ('教A000', '一般教室 (200人)')
ON CONFLICT (room_code) DO UPDATE SET name = EXCLUDED.name;
