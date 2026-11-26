import unittest
from datetime import date

from merkur import budget as B


class AllowanceTest(unittest.TestCase):
    # The worked example from the plan: 1,500 budget, 600 fixed, October.
    spending = [("2026-10-01", 45.0), ("2026-10-02", 10.0)]

    def t(self, day):
        return B.compute_today(1500, 600, self.spending, date(2026, 10, day))

    def test_plan_example(self):
        self.assertEqual(self.t(1).allowance, 29.03)
        self.assertEqual(self.t(2).allowance, 28.50)
        self.assertEqual(self.t(3).allowance, 29.14)

    def test_left_today_counts_down(self):
        t = self.t(1)
        self.assertEqual(t.left_today, round(29.03 - 45, 2))
        self.assertEqual(t.free_now, 855.0)

    def test_last_day_gets_everything_left(self):
        t = self.t(31)
        self.assertEqual(t.days_left, 1)
        self.assertEqual(t.allowance, 845.0)

    def test_over_budget_floors_at_zero(self):
        t = B.compute_today(1000, 900, [("2026-10-01", 150.0)], date(2026, 10, 2))
        self.assertEqual(t.allowance, 0)
        self.assertEqual(t.over_by, 50.0)

    def test_other_months_ignored(self):
        t = B.compute_today(1500, 600, [("2026-09-30", 500.0)], date(2026, 10, 1))
        self.assertEqual(t.allowance, 29.03)

    def test_february_leap_year(self):
        self.assertEqual(B.compute_today(290, 0, [], date(2028, 2, 1)).days_left, 29)


class MigrationAndIncomeTest(unittest.TestCase):
    def test_old_budget_becomes_income_and_bill(self):
        import sqlite3, tempfile, os
        from merkur.db import connect
        path = os.path.join(tempfile.mkdtemp(), "m.db")
        old = sqlite3.connect(path)
        old.executescript("CREATE TABLE budget_months (month TEXT PRIMARY KEY, budget REAL NOT NULL, fixed_costs REAL NOT NULL DEFAULT 0);"
                          "INSERT INTO budget_months VALUES ('2026-10', 1500, 600);")
        old.commit(); old.close()
        conn = connect(path)
        conn.close(); conn = connect(path)  # running twice must not duplicate
        self.assertEqual(conn.execute("SELECT SUM(amount) FROM income").fetchone()[0], 1500)
        self.assertEqual(conn.execute("SELECT SUM(amount) FROM bills").fetchone()[0], 600)

    def test_sale_mid_month_raises_allowance(self):
        before = B.compute_today(1500, 600, [], date(2026, 10, 11))
        after = B.compute_today(1500 + 210, 600, [], date(2026, 10, 11))
        self.assertEqual(round(after.allowance - before.allowance, 2), round(210 / 21, 2))


class DebtTest(unittest.TestCase):
    def test_payments_spread_evenly_and_sum_to_total(self):
        pays = [B.debt_payment(1000, 3, "2026-11", m) for m in ("2026-10", "2026-11", "2026-12", "2027-01", "2027-02")]
        self.assertEqual(pays, [0.0, 333.33, 333.33, 333.34, 0.0])

    def test_status(self):
        self.assertEqual(B.debt_status(1000, 3, "2026-11", "2026-12"), (2, 333.34))
        self.assertEqual(B.debt_status(1000, 3, "2026-11", "2027-01"), (3, 0.0))
        self.assertEqual(B.debt_status(1000, 3, "2026-11", "2026-10"), (None, 1000.0))


class ResetTest(unittest.TestCase):
    def test_reset_only_touches_that_month_and_keeps_a_backup(self):
        import tempfile, os
        from merkur import db
        tmp = tempfile.mkdtemp()
        db.DATA_DIR = __import__("pathlib").Path(tmp)
        conn = db.connect(os.path.join(tmp, "m.db"))
        conn.execute("INSERT INTO spending(date, amount) VALUES ('2026-10-05', 10), ('2026-11-05', 20)")
        conn.execute("INSERT INTO income(month, date, amount) VALUES ('2026-10', '2026-10-01', 100), ('2026-11', '2026-11-01', 200)")
        conn.execute("INSERT INTO bills(month, name, amount) VALUES ('2026-10', 'Rent', 5), ('2026-11', 'Rent', 5)")
        conn.execute("INSERT INTO debts(name, total, months, start_month) VALUES ('Car', 100, 10, '2026-09'), ('Phone', 50, 5, '2026-10')")
        db.reset_month(conn, "2026-10")
        self.assertEqual(conn.execute("SELECT SUM(amount) FROM spending").fetchone()[0], 20)
        self.assertEqual(conn.execute("SELECT SUM(amount) FROM income").fetchone()[0], 200)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM bills").fetchone()[0], 1)
        self.assertEqual([r[0] for r in conn.execute("SELECT name FROM debts")], ["Car"])
        self.assertEqual(len(os.listdir(os.path.join(tmp, "backups"))), 1)


class AmountTest(unittest.TestCase):
    def test_formats(self):
        for text, want in [("12.50", 12.5), ("12,50", 12.5), ("1.234,50", 1234.5), ("1,234.50", 1234.5),
                           ("€ 7", 7.0), ("3 EUR", 3.0), ("6.000", 6000.0), ("1.250.000", 1250000.0), ("6.5", 6.5)]:
            self.assertEqual(B.parse_amount(text), want, text)

    def test_rejects(self):
        for text in ["", "abc", "-5"]:
            with self.assertRaises(ValueError):
                B.parse_amount(text)


if __name__ == "__main__":
    unittest.main()


class PaydayMonthTest(unittest.TestCase):
    # Budget months that start on payday, the 28th: '2026-10' is 28 Sep to 27 Oct.

    def test_period_bounds(self):
        self.assertEqual(B.period("2026-10", 28), (date(2026, 9, 28), date(2026, 10, 27)))
        self.assertEqual(B.period("2026-03", 28), (date(2026, 2, 28), date(2026, 3, 27)))
        self.assertEqual(B.period("2026-10", 1), (date(2026, 10, 1), date(2026, 10, 31)))

    def test_payday_starts_next_month(self):
        self.assertEqual(B.period_key(date(2026, 10, 27), 28), "2026-10")
        self.assertEqual(B.period_key(date(2026, 10, 28), 28), "2026-11")
        self.assertEqual(B.period_key(date(2026, 12, 30), 28), "2027-01")

    def test_days_left_run_to_the_27th(self):
        t = B.compute_today(1700, 0, [("2026-09-29", 100.0), ("2026-09-27", 999.0)], date(2026, 10, 11), 28)
        self.assertEqual(t.days_left, 17)
        self.assertEqual(t.spent_before, 100.0)  # the 27th belongs to the month before
        self.assertEqual(t.allowance, 94.12)
