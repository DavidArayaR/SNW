CREATE TABLE IF NOT EXISTS gmail_settings (
 id TINYINT PRIMARY KEY,
 client_id VARCHAR(255), client_secret BLOB, refresh_token BLOB,
 mailbox VARCHAR(254), last_sync DATETIME, next_sync DATETIME, last_error VARCHAR(64),
 page_token TEXT, history_mode BOOLEAN DEFAULT FALSE,
 state_hash BINARY(32), verifier BLOB, session_id BIGINT UNSIGNED, expires DATETIME,
 redirect_uri VARCHAR(640), revision INT NOT NULL DEFAULT 1
);
INSERT INTO gmail_settings(id) VALUES(1) ON DUPLICATE KEY UPDATE id=id;
CREATE TABLE IF NOT EXISTS meta_accounts (
 waba VARCHAR(32) PRIMARY KEY, center_id BIGINT UNSIGNED NOT NULL,
 system_code ENUM('CRM','SNW') NOT NULL,
 FOREIGN KEY(center_id) REFERENCES centers(id)
);
CREATE TABLE IF NOT EXISTS meta_receipts (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 message_id VARCHAR(128) CHARACTER SET ascii COLLATE ascii_bin UNIQUE NOT NULL,
 waba VARCHAR(32) NOT NULL, received DATETIME NOT NULL,
 start_day DATE, end_day DATE, subtotal BIGINT, vat BIGINT, total BIGINT,
 issue VARCHAR(40), reviewed_by BIGINT UNSIGNED, reviewed_at DATETIME,
 UNIQUE(waba,start_day,end_day,total),
 INDEX(received)
);
