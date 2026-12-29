CREATE TABLE IF NOT EXISTS user_preferences (
    user_id BIGINT UNSIGNED PRIMARY KEY,
    theme ENUM('system','light','dark') NOT NULL DEFAULT 'system',
    compact BOOLEAN NOT NULL DEFAULT FALSE,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS app_settings (
    id TINYINT PRIMARY KEY CHECK (id=1),
    version INT UNSIGNED NOT NULL DEFAULT 1,
    public_url VARCHAR(512) NOT NULL,
    smtp_host VARCHAR(255) NOT NULL,
    smtp_port SMALLINT UNSIGNED NOT NULL,
    smtp_from VARCHAR(254) NOT NULL,
    smtp_user VARCHAR(254) NOT NULL,
    smtp_password BLOB NULL,
    reports_enabled BOOLEAN NOT NULL,
    snw_actor BIGINT UNSIGNED NULL,
    snw_token BLOB NULL,
    updated_by BIGINT UNSIGNED NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
);
