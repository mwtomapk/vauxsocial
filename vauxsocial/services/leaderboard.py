"""The matchday pint leaderboard and the member panels for the TV behind the bar.

During a home game's counting window the site reads that day's completed sales from Square (both tills share one
Square account) and counts pints: an item whose name contains a "pint" word counts as 1, a "half" word as 0.5,
times the quantity sold. Member savings are the Vaux Club discount Square applied, plus the value of credit pints
handed out from vouchers that day. Only venue totals are shown: never what any one person drank.

Without a Square token (demo mode) the count is simulated so the screen can be tried out.
"""
import math
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests
from flask import current_app

from ..db import ex, q, setting, setting_int

UK = ZoneInfo("Europe/London")
SQUARE_VERSION = "2025-10-16"


class SquareError(Exception):
    pass


def _words(key):
    return [w.strip().lower() for w in setting(key).split(",") if w.strip()]


def pints_in(name, quantity):
    """How many pints a sold item counts for. Halves are checked first so 'Half pint' counts 0.5."""
    n = (name or "").lower()
    try:
        qty = float(quantity or 0)
    except ValueError:
        qty = 0
    if any(w in n for w in _words("half_words")):
        return 0.5 * qty
    if any(w in n for w in _words("pint_words")):
        return 1.0 * qty
    return 0.0


def window(fx):
    """The UTC start and end of a fixture's counting window."""
    start = datetime.strptime(f"{fx['match_date']} {fx['count_from']}", "%Y-%m-%d %H:%M").replace(tzinfo=UK)
    end = datetime.strptime(f"{fx['match_date']} {fx['count_to']}", "%Y-%m-%d %H:%M").replace(tzinfo=UK)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def tally_orders(orders):
    """Pints, member discount (pence) and how many members it went to, across a list of Square orders.
    A member is counted by their Square customer; an order with no customer attached counts as one member."""
    pints, saved, members, anon = 0.0, 0, set(), 0
    member_name = setting("member_discount_name").lower()
    for o in orders:
        for li in o.get("line_items") or []:
            pints += pints_in(f"{li.get('name', '')} {li.get('variation_name', '')}", li.get("quantity"))
        got = 0
        for d in o.get("discounts") or []:
            if member_name and member_name in (d.get("name") or "").lower():
                got += int((d.get("applied_money") or {}).get("amount") or 0)
        if got:
            saved += got
            if o.get("customer_id"):
                members.add(o["customer_id"])
            else:
                anon += 1
    return round(pints, 1), saved, len(members) + anon


def _square(path, body=None):
    cfg = current_app.config["VS"]
    r = requests.request("POST" if body is not None else "GET", cfg.SQUARE_BASE + path, json=body, timeout=30,
                         headers={"Authorization": f"Bearer {cfg.SQUARE_ACCESS_TOKEN}", "Square-Version": SQUARE_VERSION})
    if r.status_code >= 400:
        raise SquareError(f"Square {r.status_code}: {r.text[:200]}")
    return r.json()


def _locations():
    cfg = current_app.config["VS"]
    if cfg.SQUARE_LOCATION_ID:
        return [cfg.SQUARE_LOCATION_ID]
    return [loc["id"] for loc in _square("/v2/locations").get("locations", []) if loc.get("status") == "ACTIVE"]


def fetch_orders(start, end):
    body = {"location_ids": _locations(), "limit": 500,
            "query": {"filter": {"state_filter": {"states": ["COMPLETED"]},
                                 "date_time_filter": {"closed_at": {"start_at": start.isoformat(), "end_at": end.isoformat()}}},
                      "sort": {"sort_field": "CLOSED_AT", "sort_order": "ASC"}}}
    orders = []
    while True:
        j = _square("/v2/orders/search", body)
        orders += j.get("orders") or []
        if not j.get("cursor"):
            return orders
        body["cursor"] = j["cursor"]


def _simulated(fx, now):
    """Demo mode: a believable count that climbs through the day towards a full matchday."""
    start, end = window(fx)
    if now <= start:
        return 0.0, 0
    mins = (min(now, end) - start).total_seconds() / 60
    pints = round(2200 * (1 - math.exp(-mins / 300)), 1)
    # about a third of pints go to members, at £5 a pint with the 10% discount: 50p saved each
    return pints, int(pints * 0.35 * 50), int(pints * 0.35 / 3.5)


def refresh(fx, now=None):
    """Update one fixture's live figures. Hand-entered results are left alone."""
    if fx["manual"]:
        return fx["pints"]
    now = now or datetime.now(timezone.utc)
    start, end = window(fx)
    if current_app.config["VS"].demo_square:
        pints, saved, visits = _simulated(fx, now)
    else:
        pints, saved, visits = tally_orders(fetch_orders(start, min(now, end)))
    ex("UPDATE fixtures SET pints=?, member_saved_pence=?, member_visits=?, updated_at=datetime('now') WHERE id=?",
       (pints, saved, visits, fx["id"]))
    return pints


def uk_today():
    return current_app.config.get("TODAY_OVERRIDE") or datetime.now(UK).date()


def todays_fixture(d=None):
    d = d or uk_today()
    return q("SELECT * FROM fixtures WHERE match_date=? ORDER BY id LIMIT 1", (d.isoformat(),), one=True)


def tick(now=None):
    """Called every 30 seconds by the scheduler: refresh today's game while its window is open (and once after)."""
    fx = todays_fixture()
    if not fx or fx["manual"]:
        return None
    now = now or datetime.now(timezone.utc)
    start, end = window(fx)
    if start <= now <= end + timedelta(minutes=5):
        return refresh(fx, now)
    return None


def credit_pints_on(d):
    """Pints handed out from member vouchers on a day (credits and tokens)."""
    rows = q("""SELECT quantity, unit_label FROM vouchers WHERE status='used' AND substr(used_at,1,10)=?""", (d.isoformat(),))
    return sum(r["quantity"] for r in rows if "PINT" in (r["unit_label"] or "").upper())


def board():
    """Everything the TV page shows."""
    today = uk_today()
    fx = todays_fixture(today)
    season = q("SELECT * FROM fixtures WHERE match_date <= ? AND (pints > 0 OR match_date < ?) ORDER BY match_date",
               (today.isoformat(), today.isoformat()))
    record = max(season, key=lambda f: f["pints"], default=None)
    credit_pints = credit_pints_on(today)
    saved_today = (fx["member_saved_pence"] if fx else 0) + credit_pints * setting_int("pint_value_pence")
    members = q("SELECT COUNT(*) c FROM members WHERE status IN ('active','cancelling')", one=True)["c"]
    joined = q("SELECT name, tv_ok FROM members WHERE joined_on=? ORDER BY id DESC", (today.isoformat(),))
    joined_today = len(joined)
    # first names only, and only for members who ticked the box when joining
    welcome = [r["name"].split()[0] for r in joined if r["tv_ok"] and r["name"].strip()][:5]
    # average per member who actually came in and got the discount today, not per member on the books
    visits = (fx["member_visits"] if fx else 0) or 0
    season_free = q("""SELECT COALESCE(SUM(quantity),0) c FROM vouchers WHERE status='used' AND UPPER(unit_label) LIKE '%PINT%'""", one=True)["c"]
    return {
        "today": dict(fx) if fx else None,
        "record": {"opponent": record["opponent"], "pints": record["pints"], "date": record["match_date"]} if record and record["pints"] else None,
        "season": [{"opponent": f["opponent"], "date": f["match_date"], "pints": f["pints"]} for f in season],
        "saved_today_pence": saved_today,
        "credit_pints_today": credit_pints,
        "free_pints_season": season_free,
        "members": members,
        "joined_today": joined_today,
        "welcome": welcome,
        "avg_saved_pence": saved_today // visits if visits else 0,
        "club_name": setting("club_name"),
        "monthly_price_pence": setting_int("monthly_price_pence"),
        "discount_pct": setting_int("discount_pct"),
        "demo": current_app.config["VS"].demo_square,
    }
