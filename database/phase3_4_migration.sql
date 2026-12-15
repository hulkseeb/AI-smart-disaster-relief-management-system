-- Phase 3 + 4 migration for XAMPP / MariaDB.  Import it in phpMyAdmin:
--   select database `disaster_relief` -> Import tab -> choose this file -> Go.
-- Safe to import more than once. It only ADDS things; existing data is not changed.

-- 1. new columns ------------------------------------------------------------
ALTER TABLE zone_coverage
  ADD COLUMN IF NOT EXISTS Escalation_Reason VARCHAR(160) NULL AFTER Alert_Level,
  ADD COLUMN IF NOT EXISTS Details LONGTEXT NULL AFTER Escalation_Reason;

ALTER TABLE relief_distribution
  ADD COLUMN IF NOT EXISTS Confirmation_Method VARCHAR(20) NULL,
  ADD COLUMN IF NOT EXISTS Recipient_Reference VARCHAR(100) NULL;

-- 2. new tables -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS delivery_confirmation (
  Confirmation_ID      INT NOT NULL AUTO_INCREMENT,
  Dis_ID               VARCHAR(10) NOT NULL,
  Receipt_Code         VARCHAR(20) NOT NULL,
  Confirmed_By_User_ID INT NOT NULL,
  Receiver_Name        VARCHAR(100) NOT NULL,
  Recipient_Reference  VARCHAR(100) DEFAULT NULL,
  Method               ENUM('QR','MANUAL') NOT NULL,
  Confirmed_At         DATETIME NOT NULL,
  Quantity             INT NOT NULL,
  Dispatch_Hash        CHAR(64) NOT NULL,
  Prev_Hash            CHAR(64) NOT NULL,
  Record_Hash          CHAR(64) NOT NULL,
  Created_At           DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (Confirmation_ID),
  UNIQUE KEY uq_conf_dis (Dis_ID),
  UNIQUE KEY uq_conf_prev (Prev_Hash),
  KEY idx_conf_user (Confirmed_By_User_ID),
  CONSTRAINT fk_conf_dis  FOREIGN KEY (Dis_ID) REFERENCES relief_distribution (Dis_ID),
  CONSTRAINT fk_conf_user FOREIGN KEY (Confirmed_By_User_ID) REFERENCES app_user (User_ID)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

CREATE TABLE IF NOT EXISTS ledger_checkpoint (
  Checkpoint_ID        INT NOT NULL AUTO_INCREMENT,
  Chain                ENUM('dispatch','confirmation') NOT NULL,
  Latest_Entry_ID      INT NOT NULL,
  Entry_Count          INT NOT NULL,
  Head_Hash            CHAR(64) NOT NULL,
  Prev_Checkpoint_Hash CHAR(64) NOT NULL,
  Checkpoint_Hash      CHAR(64) NOT NULL,
  Created_At           DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  Created_By           INT DEFAULT NULL,
  Note                 VARCHAR(200) DEFAULT NULL,
  PRIMARY KEY (Checkpoint_ID),
  KEY idx_cp_chain (Chain, Checkpoint_ID),
  CONSTRAINT fk_cp_user FOREIGN KEY (Created_By) REFERENCES app_user (User_ID)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

CREATE TABLE IF NOT EXISTS ledger_verification_log (
  Run_ID               INT NOT NULL AUTO_INCREMENT,
  Run_At               DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  Run_By               INT DEFAULT NULL,
  Is_Valid             TINYINT(1) NOT NULL,
  Dispatch_Entries     INT NOT NULL,
  Confirmation_Entries INT NOT NULL,
  Problem_Count        INT NOT NULL,
  Summary              VARCHAR(255) DEFAULT NULL,
  PRIMARY KEY (Run_ID),
  KEY idx_vlog_time (Run_At),
  CONSTRAINT fk_vlog_user FOREIGN KEY (Run_By) REFERENCES app_user (User_ID)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

-- 3. ledger tables are append-only (no edit, no delete) ----------------------
DROP TRIGGER IF EXISTS trg_ledger_no_update;
CREATE TRIGGER trg_ledger_no_update BEFORE UPDATE ON delivery_ledger FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'delivery_ledger is append-only: rows cannot be edited. Record a correction as a new audit event instead.';
DROP TRIGGER IF EXISTS trg_ledger_no_delete;
CREATE TRIGGER trg_ledger_no_delete BEFORE DELETE ON delivery_ledger FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'delivery_ledger is append-only: rows cannot be deleted. Record a correction as a new audit event instead.';

DROP TRIGGER IF EXISTS trg_confirmation_no_update;
CREATE TRIGGER trg_confirmation_no_update BEFORE UPDATE ON delivery_confirmation FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'delivery_confirmation is append-only: rows cannot be edited. Record a correction as a new audit event instead.';
DROP TRIGGER IF EXISTS trg_confirmation_no_delete;
CREATE TRIGGER trg_confirmation_no_delete BEFORE DELETE ON delivery_confirmation FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'delivery_confirmation is append-only: rows cannot be deleted. Record a correction as a new audit event instead.';

DROP TRIGGER IF EXISTS trg_checkpoint_no_update;
CREATE TRIGGER trg_checkpoint_no_update BEFORE UPDATE ON ledger_checkpoint FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'ledger_checkpoint is append-only: rows cannot be edited. Record a correction as a new audit event instead.';
DROP TRIGGER IF EXISTS trg_checkpoint_no_delete;
CREATE TRIGGER trg_checkpoint_no_delete BEFORE DELETE ON ledger_checkpoint FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'ledger_checkpoint is append-only: rows cannot be deleted. Record a correction as a new audit event instead.';

DROP TRIGGER IF EXISTS trg_vlog_no_update;
CREATE TRIGGER trg_vlog_no_update BEFORE UPDATE ON ledger_verification_log FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'ledger_verification_log is append-only: rows cannot be edited. Record a correction as a new audit event instead.';
DROP TRIGGER IF EXISTS trg_vlog_no_delete;
CREATE TRIGGER trg_vlog_no_delete BEFORE DELETE ON ledger_verification_log FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'ledger_verification_log is append-only: rows cannot be deleted. Record a correction as a new audit event instead.';

-- 4. baseline checkpoint of the existing ledger (only once) ------------------
INSERT INTO ledger_checkpoint (Chain, Latest_Entry_ID, Entry_Count, Head_Hash, Prev_Checkpoint_Hash, Checkpoint_Hash, Note)
SELECT 'dispatch', l.Ledger_ID, c.n, l.Record_Hash, REPEAT('0', 64),
       SHA2(CONCAT_WS('|', REPEAT('0', 64), 'dispatch', l.Ledger_ID, c.n, l.Record_Hash), 256),
       'Baseline taken when Phase 3/4 was installed. Deliveries up to this entry are legacy records.'
  FROM delivery_ledger l
  JOIN (SELECT COUNT(*) AS n, MAX(Ledger_ID) AS mx FROM delivery_ledger) c ON c.mx = l.Ledger_ID
 WHERE NOT EXISTS (SELECT 1 FROM ledger_checkpoint WHERE Chain = 'dispatch');
