CREATE TABLE IF NOT EXISTS budgets (
 id BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
 center_id BIGINT UNSIGNED NOT NULL,
 FOREIGN KEY(center_id) REFERENCES centers(id),
 category_id BIGINT UNSIGNED NOT NULL,
 FOREIGN KEY(category_id) REFERENCES categories(id),
 starts DATE NOT NULL, ends DATE NOT NULL,
 amount DECIMAL(24,0) NOT NULL CHECK(amount>0),
 used_amount DECIMAL(30,0) NOT NULL DEFAULT 0,
 version INT NOT NULL DEFAULT 1,
 subscribe BIGINT UNSIGNED NULL,
 FOREIGN KEY(subscribe) REFERENCES users(id),
 UNIQUE(center_id,category_id,starts,ends)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS budget_levels (
 budget_id BIGINT UNSIGNED NOT NULL,
 FOREIGN KEY(budget_id) REFERENCES budgets(id),
 level_pct SMALLINT NOT NULL,
 PRIMARY KEY(budget_id,level_pct)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS budget_alerts (
 id BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
 budget_id BIGINT UNSIGNED NOT NULL,
 FOREIGN KEY(budget_id) REFERENCES budgets(id),
 level_pct SMALLINT NOT NULL,
 crossed_at DATETIME NOT NULL,
 spent DECIMAL(30,0) NOT NULL,
 target DECIMAL(24,0) NOT NULL,
 recipient BIGINT UNSIGNED NULL,
 FOREIGN KEY(recipient) REFERENCES users(id),
 UNIQUE(budget_id,level_pct)
) ENGINE=InnoDB;

CREATE TRIGGER IF NOT EXISTS budget_threshold AFTER UPDATE ON budgets FOR EACH ROW
INSERT INTO budget_alerts(budget_id,level_pct,crossed_at,spent,target,recipient)
 SELECT NEW.id,level_pct,UTC_TIMESTAMP(),NEW.used_amount,NEW.amount,NEW.subscribe
 FROM budget_levels WHERE budget_id=NEW.id AND NEW.used_amount*100>=NEW.amount*level_pct
 ON DUPLICATE KEY UPDATE id=budget_alerts.id;

CREATE TRIGGER IF NOT EXISTS budget_add AFTER INSERT ON movements FOR EACH ROW
UPDATE budgets SET used_amount=used_amount+NEW.cut_amount+NEW.payable
 WHERE NEW.status='active' AND center_id=NEW.center_id AND category_id=NEW.category_id
 AND NEW.effective_date BETWEEN starts AND ends;

CREATE TRIGGER IF NOT EXISTS budget_change AFTER UPDATE ON movements FOR EACH ROW
UPDATE budgets SET used_amount=used_amount
 -IF(OLD.status='active' AND center_id=OLD.center_id AND category_id=OLD.category_id
 AND OLD.effective_date BETWEEN starts AND ends,OLD.cut_amount+OLD.payable,0)
 +IF(NEW.status='active' AND center_id=NEW.center_id AND category_id=NEW.category_id
 AND NEW.effective_date BETWEEN starts AND ends,NEW.cut_amount+NEW.payable,0)
 WHERE (center_id=OLD.center_id AND category_id=OLD.category_id AND OLD.effective_date BETWEEN starts AND ends)
 OR (center_id=NEW.center_id AND category_id=NEW.category_id AND NEW.effective_date BETWEEN starts AND ends);
