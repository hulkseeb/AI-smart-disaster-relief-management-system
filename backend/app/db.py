import os
import pymysql
from pymysql.cursors import DictCursor

# XAMPP defaults. Override with environment variables if needed.
CFG = dict(
    host=os.getenv("DB_HOST", "localhost"),
    user=os.getenv("DB_USER", "root"),
    password=os.getenv("DB_PASS", ""),
    database=os.getenv("DB_NAME", "disaster_relief"),
    charset="utf8mb4",
    cursorclass=DictCursor,
    autocommit=True,
)


def query(sql, params=()):
    conn = pymysql.connect(**CFG)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()
    finally:
        conn.close()


def execute(sql, params=()):
    conn = pymysql.connect(**CFG)
    try:
        with conn.cursor() as cur:
            return cur.execute(sql, params)
    finally:
        conn.close()

def execute_many(sql, rows):
    """Execute a batch using one database connection."""
    conn = pymysql.connect(**CFG)
    try:
        with conn.cursor() as cur:
            return cur.executemany(sql, rows)
    finally:
        conn.close()
