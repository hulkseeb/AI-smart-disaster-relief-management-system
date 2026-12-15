"""Phase 3 + 4 database migration (Unreached-Zone Detection, Verified Delivery Tracking).

Run once from the backend folder:      python apply_phase3_4_migration.py
It is safe to run again: every step first checks whether the change already exists.

What it adds (and ONLY what is missing from the existing database):
  zone_coverage         + Escalation_Reason, Details (per-resource breakdown as JSON)
  relief_distribution   + Confirmation_Method, Recipient_Reference
  delivery_confirmation   NEW  hash-chained record of every confirmed delivery
  ledger_checkpoint       NEW  periodic anchors that expose deletion of the newest entries
  ledger_verification_log NEW  one row for every ledger verification that was run
  triggers                block UPDATE and DELETE on the four ledger tables above and delivery_ledger

What it does NOT touch: delivery_ledger columns, the existing dispatch trigger, v_ledger_verification,
the existing receipt-code trigger, or any existing data.
"""
import sys

import pymysql

from app.db import CFG

COLLATE = "ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci"

TABLES = {
    "delivery_confirmation": f"""
        CREATE TABLE delivery_confirmation (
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
        ) {COLLATE}""",
    "ledger_checkpoint": f"""
        CREATE TABLE ledger_checkpoint (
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
        ) {COLLATE}""",
    "ledger_verification_log": f"""
        CREATE TABLE ledger_verification_log (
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
        ) {COLLATE}""",
}

COLUMNS = [
    ("zone_coverage", "Escalation_Reason", "VARCHAR(160) NULL AFTER Alert_Level"),
    ("zone_coverage", "Details", "LONGTEXT NULL AFTER Escalation_Reason"),
    ("relief_distribution", "Confirmation_Method", "VARCHAR(20) NULL"),
    ("relief_distribution", "Recipient_Reference", "VARCHAR(100) NULL"),
]

# Ledger tables are append-only: nobody may edit or delete a row through SQL by accident.
# (Someone with full database rights can still drop these triggers, which is exactly why the
#  hash chain and the checkpoints exist: tampering is not prevented for an administrator, it is detected.)
IMMUTABLE = {
    "delivery_ledger": "ledger",
    "delivery_confirmation": "confirmation",
    "ledger_checkpoint": "checkpoint",
    "ledger_verification_log": "vlog",
}

BASELINE_CHECKPOINT = """
    INSERT INTO ledger_checkpoint
      (Chain, Latest_Entry_ID, Entry_Count, Head_Hash, Prev_Checkpoint_Hash, Checkpoint_Hash, Note)
    SELECT 'dispatch', l.Ledger_ID, c.n, l.Record_Hash, REPEAT('0', 64),
           SHA2(CONCAT_WS('|', REPEAT('0', 64), 'dispatch', l.Ledger_ID, c.n, l.Record_Hash), 256),
           'Baseline taken when Phase 3/4 was installed. Deliveries up to this entry are legacy records.'
      FROM delivery_ledger l
      JOIN (SELECT COUNT(*) AS n, MAX(Ledger_ID) AS mx FROM delivery_ledger) c ON c.mx = l.Ledger_ID
     WHERE NOT EXISTS (SELECT 1 FROM ledger_checkpoint WHERE Chain = 'dispatch')"""


def _exists(cur, sql, params):
    cur.execute(sql, params)
    return cur.fetchone() is not None


def main():
    conn = pymysql.connect(**{**CFG, "autocommit": True})
    done, skipped = [], []
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DATABASE() AS db")
            print(f"Database: {cur.fetchone()['db']}")
            for table in ("zone_coverage", "relief_distribution", "delivery_ledger", "app_user"):
                if not _exists(cur, "SELECT 1 FROM information_schema.tables WHERE table_schema=DATABASE() AND table_name=%s", (table,)):
                    sys.exit(f"Table '{table}' was not found. Import database/disaster_relief.sql first.")

            for table, column, ddl in COLUMNS:
                label = f"column {table}.{column}"
                if _exists(cur, "SELECT 1 FROM information_schema.columns WHERE table_schema=DATABASE() AND table_name=%s AND column_name=%s", (table, column)):
                    skipped.append(label)
                else:
                    cur.execute(f"ALTER TABLE `{table}` ADD COLUMN `{column}` {ddl}")
                    done.append(label)

            for table, ddl in TABLES.items():
                if _exists(cur, "SELECT 1 FROM information_schema.tables WHERE table_schema=DATABASE() AND table_name=%s", (table,)):
                    skipped.append(f"table {table}")
                else:
                    cur.execute(ddl)
                    done.append(f"table {table}")

            for table, tag in IMMUTABLE.items():
                for action in ("UPDATE", "DELETE"):
                    name = f"trg_{tag}_no_{action.lower()}"
                    exists = _exists(cur, "SELECT 1 FROM information_schema.triggers WHERE trigger_schema=DATABASE() AND trigger_name=%s", (name,))
                    cur.execute(f"DROP TRIGGER IF EXISTS `{name}`")
                    cur.execute(
                        f"CREATE TRIGGER `{name}` BEFORE {action} ON `{table}` FOR EACH ROW "
                        f"SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = "
                        f"'{table} is append-only: rows cannot be {'edited' if action == 'UPDATE' else 'deleted'}. "
                        f"Record a correction as a new audit event instead.'"
                    )
                    (skipped if exists else done).append(f"trigger {name}" + (" (refreshed)" if exists else ""))

            added = cur.execute(BASELINE_CHECKPOINT)
            (done if added else skipped).append("baseline checkpoint of the existing dispatch ledger")
    finally:
        conn.close()

    print("\nApplied:" if done else "\nNothing new to apply.")
    for d in done:
        print("  +", d)
    if skipped:
        print("Already present:")
        for s in skipped:
            print("  =", s)
    print("\nMigration finished.")


if __name__ == "__main__":
    main()
