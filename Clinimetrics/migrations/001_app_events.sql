CREATE TABLE IF NOT EXISTS cf_app_events (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    occurred_utc DATETIME(6) NOT NULL,
    event_type VARCHAR(64) NOT NULL,
    request_id CHAR(36) NOT NULL,
    INDEX idx_occurred (occurred_utc)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
