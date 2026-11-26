"""Budget math: the daily allowance re-spreads what is left over the days left.

allowance today = (income - bills - spent before today) / days left, today included

Income and bills count for the whole month as soon as they are entered.

A budget month follows payday: with START_DAY = 28, month '2026-10' runs from 28 Sep to 27 Oct.
Set START_DAY = 1 for plain calendar months.
"""
import calendar
from dataclasses import dataclass
from datetime import date, timedelta

START_DAY = 28  # payday: the budget month starts on this day of the month before

INCOME_SOURCES = {"salary": "My salary", "sold": "Sold something", "gf": "Partner income", "other": "Other income"}
CATEGORIES = ["groceries", "eating out", "transport", "home", "tech", "fun", "health", "paying back", "other"]


def month_key(d):
    return f"{d.year:04d}-{d.month:02d}"


def days_in_month(d):
    return calendar.monthrange(d.year, d.month)[1]


def period(key, start_day=1):
    """(first day, last day) of budget month 'YYYY-MM'. With start_day 28, '2026-10' is 28 Sep to 27 Oct."""
    named = date(int(key[:4]), int(key[5:7]), 1)
    if start_day <= 1:
        return named, named.replace(day=days_in_month(named))
    before = named - timedelta(days=1)
    start = before.replace(day=min(start_day, days_in_month(before)))
    end = named.replace(day=min(start_day, days_in_month(named))) - timedelta(days=1)
    return start, end


def period_key(d, start_day=1):
    """The budget month a day belongs to: from the start day on, it is already next month's budget."""
    if start_day > 1 and d.day >= min(start_day, days_in_month(d)):
        return month_key(d.replace(day=28) + timedelta(days=4))
    return month_key(d)


def parse_amount(text):
    """Accepts '12.50', '12,50', '1.234,50' and '€ 12'. Returns a float or raises ValueError."""
    s = str(text).strip().replace("€", "").replace("EUR", "").replace(" ", "")
    if not s:
        raise ValueError("empty amount")
    if "," in s and "." in s:
        # whichever comes last is the decimal separator
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    elif "." in s and all(len(g) == 3 for g in s.split(".")[1:]):
        s = s.replace(".", "")  # '6.000' or '1.250.000': dots are thousands separators
    value = round(float(s), 2)
    if value < 0:
        raise ValueError("amount must be positive")
    return value


@dataclass
class Today:
    month: str
    budget: float
    fixed_costs: float
    flexible: float          # budget - fixed costs
    spent_before: float      # this month, before today
    spent_today: float
    days_left: int           # including today
    allowance: float         # what you may spend today
    left_today: float        # allowance - spent today (can go negative)
    free_now: float          # flexible - everything spent so far this month
    over_by: float           # > 0 when the month is already over budget


def compute_today(budget, fixed_costs, spending, today, start_day=1):
    """spending: iterable of (date 'YYYY-MM-DD', amount) for today's budget month."""
    key = period_key(today, start_day)
    first, last = period(key, start_day)
    iso = today.isoformat()
    spent_before = sum(a for d, a in spending if first.isoformat() <= d < iso)
    spent_today = sum(a for d, a in spending if d == iso)
    flexible = budget - fixed_costs
    days_left = (last - today).days + 1
    free = flexible - spent_before
    allowance = max(free, 0) / days_left
    free_now = free - spent_today
    return Today(
        month=key, budget=budget, fixed_costs=fixed_costs, flexible=round(flexible, 2),
        spent_before=round(spent_before, 2), spent_today=round(spent_today, 2),
        days_left=days_left, allowance=round(allowance, 2),
        left_today=round(allowance - spent_today, 2), free_now=round(free_now, 2),
        over_by=round(max(-free_now, 0), 2),
    )


def daily_series(budget, fixed_costs, spending, key, until, start_day=1):
    """Per day of budget month `key` up to `until`: (day, allowance that morning, spent that day)."""
    out = []
    d, last = period(key, start_day)
    while d <= min(last, until):
        t = compute_today(budget, fixed_costs, spending, d, start_day)
        out.append((d, t.allowance, t.spent_today))
        d += timedelta(days=1)
    return out


DEBT_KINDS = {"loan": "Loan", "credit": "Credit"}


def add_months(key, n):
    """'YYYY-MM' moved by n months (n may be negative)."""
    i = int(key[:4]) * 12 + int(key[5:7]) - 1 + n
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


def months_between(a, b):
    """Whole months from 'YYYY-MM' a to 'YYYY-MM' b."""
    return (int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7])


def debt_payment(total, months, start_month, month):
    """What a loan or credit costs in `month`. Even payments; the last one absorbs the rounding."""
    i = months_between(start_month, month)
    if not 0 <= i < months:
        return 0.0
    regular = round(total / months, 2)
    return round(total - regular * (months - 1), 2) if i == months - 1 else regular


def debt_status(total, months, start_month, month):
    """(payment number this month or None, amount still owed after this month's payment)."""
    i = months_between(start_month, month)
    done = min(max(i + 1, 0), months)
    regular = round(total / months, 2)
    left = 0.0 if done == months else round(total - regular * done, 2)
    return (i + 1 if 0 <= i < months else None), left


def month_summary(budget, fixed_costs, spending):
    spent = round(sum(a for _, a in spending), 2)
    return {"spent": spent, "saved": round(budget - fixed_costs - spent, 2)}
