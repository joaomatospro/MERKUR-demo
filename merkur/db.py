"""SQLite storage. One file, created on first run."""
import os
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# MERKUR_DATA points the whole app at another data folder (the demo uses demo-data/)
DATA_DIR = Path(os.environ["MERKUR_DATA"]).expanduser().resolve() if os.environ.get("MERKUR_DATA") else ROOT / "data"
DB_PATH = DATA_DIR / "merkur.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS budget_months (
    month        TEXT PRIMARY KEY,          -- 'YYYY-MM'
    budget       REAL NOT NULL,             -- EUR for the whole month
    fixed_costs  REAL NOT NULL DEFAULT 0    -- rent, subscriptions; taken off once
);
CREATE TABLE IF NOT EXISTS spending (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    date        TEXT NOT NULL,              -- 'YYYY-MM-DD'
    amount      REAL NOT NULL,              -- EUR
    category    TEXT NOT NULL DEFAULT 'other',
    note        TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS spending_date ON spending(date);
CREATE TABLE IF NOT EXISTS income (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    month       TEXT NOT NULL,              -- 'YYYY-MM' the money is for
    date        TEXT NOT NULL,              -- 'YYYY-MM-DD' received
    amount      REAL NOT NULL,              -- EUR
    source      TEXT NOT NULL DEFAULT 'salary',
    note        TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS income_month ON income(month);
CREATE TABLE IF NOT EXISTS bills (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    month       TEXT NOT NULL,              -- 'YYYY-MM'
    name        TEXT NOT NULL,
    amount      REAL NOT NULL               -- EUR
);
CREATE INDEX IF NOT EXISTS bills_month ON bills(month);
CREATE TABLE IF NOT EXISTS debts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    kind        TEXT NOT NULL DEFAULT 'loan',   -- 'loan' or 'credit'
    total       REAL NOT NULL,                  -- EUR to pay back in total
    months      INTEGER NOT NULL,               -- number of monthly payments
    start_month TEXT NOT NULL,                  -- 'YYYY-MM' of the first payment
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS owed (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,              -- who you owe: a friend or family
    base        REAL NOT NULL,              -- what you owe now = base - everything paid back so far
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS owed_payments (
    owed_id     INTEGER NOT NULL,
    spending_id INTEGER NOT NULL            -- the payment is a spending entry; deleting it undoes the payment
);
CREATE TABLE IF NOT EXISTS months_started (
    month       TEXT PRIMARY KEY            -- bills were carried over into this month once
);
"""


def connect(path=None):
    path = Path(path) if path else DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    migrate(conn)
    return conn


def backup(conn, label):
    """Copy the whole database to data/backups/ before anything big is deleted."""
    from datetime import datetime
    folder = DATA_DIR / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"merkur-{label}-{datetime.now():%Y-%m-%d-%H%M%S}.db"
    conn.commit()  # a backup waits forever on this connection's own open transaction
    out = sqlite3.connect(dest)
    conn.backup(out)
    out.close()
    return dest


def reset_month(conn, month):
    """Delete everything entered for one month: spending, income, bills and credit started that month."""
    backup(conn, f"before-reset-{month}")
    from .budget import START_DAY, period
    first, last = period(month, START_DAY)
    conn.execute("DELETE FROM spending WHERE date BETWEEN ? AND ?", (first.isoformat(), last.isoformat()))
    conn.execute("DELETE FROM income WHERE month=?", (month,))
    conn.execute("DELETE FROM bills WHERE month=?", (month,))
    conn.execute("DELETE FROM debts WHERE start_month=?", (month,))
    conn.commit()


def migrate(conn):
    """Step 1 stored one budget number per month; turn it into an income entry and a bill."""
    for row in conn.execute(
        "SELECT month, budget, fixed_costs FROM budget_months WHERE month NOT IN (SELECT month FROM months_started)"
    ).fetchall():
        m = row["month"]
        conn.execute("INSERT INTO income(month, date, amount, source, note) VALUES (?,?,?,?,?)",
                     (m, m + "-01", row["budget"], "other", "Monthly budget from first setup"))
        if row["fixed_costs"]:
            conn.execute("INSERT INTO bills(month, name, amount) VALUES (?,?,?)", (m, "Fixed costs", row["fixed_costs"]))
        conn.execute("INSERT INTO months_started VALUES (?)", (m,))
    # pay-in-3 started before MERKUR knew about it: remember how many parts were paid, so it reads "payment 2 of 3"
    if "paid_before" not in [c[1] for c in conn.execute("PRAGMA table_info(debts)")]:
        conn.execute("ALTER TABLE debts ADD COLUMN paid_before INTEGER NOT NULL DEFAULT 0")
        import re
        for r in conn.execute("SELECT id, name FROM debts").fetchall():
            m = re.search(r" \((\d+) of \d+ paid before\)$", r["name"])
            if m:
                conn.execute("UPDATE debts SET name=?, paid_before=? WHERE id=?", (r["name"][:m.start()], int(m.group(1)), r["id"]))
    # parts paid before belong in the months they were paid: start earlier, with the full total
    from .budget import add_months
    for r in conn.execute("SELECT id, total, months, start_month, paid_before FROM debts WHERE paid_before > 0").fetchall():
        part = r["total"] / r["months"]
        conn.execute("UPDATE debts SET total=?, months=?, start_month=?, paid_before=0 WHERE id=?",
                     (round(r["total"] + part * r["paid_before"], 2), r["months"] + r["paid_before"],
                      add_months(r["start_month"], -r["paid_before"]), r["id"]))
    conn.commit()
