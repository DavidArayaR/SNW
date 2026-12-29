CREATE TABLE IF NOT EXISTS roles (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    code VARCHAR(20) NOT NULL UNIQUE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS users (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    email VARCHAR(254) NOT NULL UNIQUE,
    name VARCHAR(150) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS centers (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    code VARCHAR(32) NOT NULL,
    name VARCHAR(160) NOT NULL,
    color CHAR(7) NOT NULL,
    sort_order INT NOT NULL DEFAULT 0,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE(code),
    snw_ref VARCHAR(120) UNIQUE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS memberships (
    user_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (user_id) REFERENCES users(id),
    center_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (center_id) REFERENCES centers(id),
    role_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (role_id) REFERENCES roles(id),
    PRIMARY KEY(user_id,center_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS invitations (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    email VARCHAR(254) NOT NULL,
    role_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (role_id) REFERENCES roles(id),
    invited_by BIGINT UNSIGNED NOT NULL, FOREIGN KEY (invited_by) REFERENCES users(id),
    used_at DATETIME(6),
    token_hash BINARY(32) NOT NULL UNIQUE,
    expires_at DATETIME(6) NOT NULL,
    revoked_at DATETIME(6),
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    INDEX(email)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS invitation_centers (
    invitation_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (invitation_id) REFERENCES invitations(id),
    center_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (center_id) REFERENCES centers(id),
    PRIMARY KEY(invitation_id,center_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS sessions (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    user_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (user_id) REFERENCES users(id),
    token_hash BINARY(32) NOT NULL UNIQUE,
    expires_at DATETIME(6) NOT NULL,
    revoked_at DATETIME(6),
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    INDEX(user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS password_resets (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    user_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (user_id) REFERENCES users(id),
    token_hash BINARY(32) NOT NULL UNIQUE,
    expires_at DATETIME(6) NOT NULL,
    revoked_at DATETIME(6),
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    INDEX(user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS categories (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    code VARCHAR(32) NOT NULL,
    name VARCHAR(160) NOT NULL,
    color CHAR(7) NOT NULL,
    sort_order INT NOT NULL DEFAULT 0,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE(code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS channels (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    code VARCHAR(32) NOT NULL,
    name VARCHAR(160) NOT NULL,
    color CHAR(7) NOT NULL,
    sort_order INT NOT NULL DEFAULT 0,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE(code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS subcategories (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    category_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (category_id) REFERENCES categories(id),
    code VARCHAR(32) NOT NULL,
    name VARCHAR(160) NOT NULL,
    color CHAR(7) NOT NULL,
    sort_order INT NOT NULL DEFAULT 0,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE(category_id,code),
    UNIQUE(category_id,id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS catalog (
    center_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (center_id) REFERENCES centers(id),
    category_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (category_id) REFERENCES categories(id),
    channel_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (channel_id) REFERENCES channels(id),
    active BOOLEAN NOT NULL DEFAULT TRUE,
    PRIMARY KEY(center_id,category_id,channel_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS periods (
    center_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (center_id) REFERENCES centers(id),
    period_start DATE NOT NULL,
    CHECK(DAY(period_start)=1),
    closed_at DATETIME(6),
    closed_by BIGINT UNSIGNED NULL, FOREIGN KEY (closed_by) REFERENCES users(id),
    PRIMARY KEY(center_id,period_start)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS recurrences (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    center_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (center_id) REFERENCES centers(id),
    category_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (category_id) REFERENCES categories(id),
    channel_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (channel_id) REFERENCES channels(id),
    next_date DATE NOT NULL,
    rule_json JSON NOT NULL,
    amount DECIMAL(20,0) NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_by BIGINT UNSIGNED NOT NULL, FOREIGN KEY (created_by) REFERENCES users(id),
    updated_by BIGINT UNSIGNED NOT NULL, FOREIGN KEY (updated_by) REFERENCES users(id),
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    version BIGINT UNSIGNED NOT NULL DEFAULT 1
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS movements (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    center_id BIGINT UNSIGNED NOT NULL,
    period_start DATE NOT NULL,
    effective_date DATE NOT NULL,
    category_id BIGINT UNSIGNED NOT NULL,
    channel_id BIGINT UNSIGNED NOT NULL,
    subcategory_id BIGINT UNSIGNED,
    recurrence_id BIGINT UNSIGNED NULL, FOREIGN KEY (recurrence_id) REFERENCES recurrences(id),
    FOREIGN KEY(center_id,period_start) REFERENCES periods(center_id,period_start),
    CHECK(EXTRACT(YEAR_MONTH FROM effective_date)=EXTRACT(YEAR_MONTH FROM period_start)),
    FOREIGN KEY(center_id,category_id,channel_id) REFERENCES catalog(center_id,category_id,channel_id),
    FOREIGN KEY(category_id,subcategory_id) REFERENCES subcategories(category_id,id),
    currency CHAR(3) NOT NULL DEFAULT 'CLP' CHECK(currency='CLP'),
    cut_amount DECIMAL(20,0) NOT NULL CHECK(cut_amount>=0),
    payable DECIMAL(20,0) NOT NULL CHECK(payable>=0),
    initial_estimate DECIMAL(20,0) NULL CHECK(initial_estimate>=0),
    estimate DECIMAL(20,0) NULL CHECK(estimate>=0),
    confirmed DECIMAL(20,0) NULL CHECK(confirmed>=0),
    CHECK(COALESCE(confirmed,estimate) IS NOT NULL AND cut_amount+payable=COALESCE(confirmed,estimate)),
    status ENUM('draft','active','void') NOT NULL DEFAULT 'active',
    origin VARCHAR(40) NOT NULL,
    external_ref VARCHAR(180) COLLATE utf8mb4_bin,
    description TEXT NOT NULL,
    created_by BIGINT UNSIGNED NOT NULL, FOREIGN KEY (created_by) REFERENCES users(id),
    updated_by BIGINT UNSIGNED NOT NULL, FOREIGN KEY (updated_by) REFERENCES users(id),
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    version BIGINT UNSIGNED NOT NULL DEFAULT 1,
    UNIQUE(center_id,origin,external_ref),
    INDEX(center_id,effective_date,category_id),
    INDEX(center_id,category_id,effective_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS distributions (
    movement_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (movement_id) REFERENCES movements(id),
    center_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (center_id) REFERENCES centers(id),
    amount DECIMAL(20,0) NOT NULL CHECK(amount>=0),
    PRIMARY KEY(movement_id,center_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS daily_notes (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    center_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (center_id) REFERENCES centers(id),
    effective_date DATE NOT NULL,
    body TEXT NOT NULL,
    created_by BIGINT UNSIGNED NOT NULL, FOREIGN KEY (created_by) REFERENCES users(id),
    updated_by BIGINT UNSIGNED NOT NULL, FOREIGN KEY (updated_by) REFERENCES users(id),
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    version BIGINT UNSIGNED NOT NULL DEFAULT 1,
    UNIQUE(center_id,effective_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS operations (
    operation_id CHAR(36) PRIMARY KEY,
    user_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (user_id) REFERENCES users(id),
    center_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (center_id) REFERENCES centers(id),
    request_hash BINARY(32) NOT NULL,
    result_json JSON,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS sync_points (
    center_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (center_id) REFERENCES centers(id),
    period_start DATE NOT NULL,
    last_seq BIGINT UNSIGNED NOT NULL DEFAULT 0,
    PRIMARY KEY(center_id,period_start)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS changes (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    operation_id CHAR(36) NOT NULL,
    FOREIGN KEY(operation_id) REFERENCES operations(operation_id),
    center_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (center_id) REFERENCES centers(id),
    period_start DATE NOT NULL,
    seq BIGINT UNSIGNED NOT NULL,
    entity VARCHAR(32) NOT NULL,
    entity_id BIGINT UNSIGNED NOT NULL,
    field_name VARCHAR(40) NOT NULL,
    before_json JSON,
    after_json JSON NOT NULL,
    version BIGINT UNSIGNED NOT NULL DEFAULT 1,
    published_at DATETIME(6),
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE(center_id,period_start,seq),
    INDEX(entity,entity_id,field_name,version),
    INDEX(published_at,id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS cell_locks (
    movement_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (movement_id) REFERENCES movements(id),
    field_name VARCHAR(40) NOT NULL,
    session_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (session_id) REFERENCES sessions(id),
    expires_at DATETIME(6) NOT NULL,
    PRIMARY KEY(movement_id,field_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS integrations (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    center_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (center_id) REFERENCES centers(id),
    source_name VARCHAR(40) NOT NULL,
    external_ref VARCHAR(180) NOT NULL,
    payload_hash BINARY(32) NOT NULL,
    movement_id BIGINT UNSIGNED NULL, FOREIGN KEY (movement_id) REFERENCES movements(id),
    status VARCHAR(30) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE(center_id,source_name,external_ref)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS report_schedules (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    center_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (center_id) REFERENCES centers(id),
    schedule_json JSON NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_by BIGINT UNSIGNED NOT NULL, FOREIGN KEY (created_by) REFERENCES users(id),
    updated_by BIGINT UNSIGNED NOT NULL, FOREIGN KEY (updated_by) REFERENCES users(id),
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    version BIGINT UNSIGNED NOT NULL DEFAULT 1
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS report_recipients (
    schedule_id BIGINT UNSIGNED NOT NULL, FOREIGN KEY (schedule_id) REFERENCES report_schedules(id),
    email VARCHAR(254) NOT NULL,
    PRIMARY KEY(schedule_id,email)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS delivery_log (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    schedule_id BIGINT UNSIGNED NULL, FOREIGN KEY (schedule_id) REFERENCES report_schedules(id),
    email VARCHAR(254) NOT NULL,
    kind VARCHAR(32) NOT NULL,
    status VARCHAR(32) NOT NULL,
    detail VARCHAR(255),
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS settings (
    setting_key VARCHAR(100) PRIMARY KEY,
    value_json JSON NOT NULL,
    created_by BIGINT UNSIGNED NOT NULL, FOREIGN KEY (created_by) REFERENCES users(id),
    updated_by BIGINT UNSIGNED NOT NULL, FOREIGN KEY (updated_by) REFERENCES users(id),
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    version BIGINT UNSIGNED NOT NULL DEFAULT 1
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
