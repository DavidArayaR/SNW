ALTER TABLE cell_locks ADD COLUMN IF NOT EXISTS lease CHAR(36) NULL;

CREATE INDEX IF NOT EXISTS idx_lock_expiry ON cell_locks(expires_at);

ALTER TABLE periods ADD COLUMN IF NOT EXISTS state ENUM('open','review','closed','reopened') NOT NULL DEFAULT 'open';

UPDATE periods SET state='closed' WHERE closed_at IS NOT NULL;
