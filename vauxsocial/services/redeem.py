"""Redeeming at the bar without a PIN or tokens.

The member taps "Show to staff now" at the bar. The voucher is used on the server at that moment, and their phone
shows a 60-second live screen: today's colour (changes daily, shown to staff on the staff page), a ticking clock,
their first name and the quantity. A screenshot or recording shows the wrong time; one from another day shows the
wrong colour. If the end-of-day check ever shows more free pints rung in Square than were redeemed, switch on the
staff code in Settings: a 4-digit code that changes every 10 minutes, shown on the member's screen and the staff page.
"""
import hashlib
import hmac
import time
from datetime import date, datetime, timedelta, timezone

from flask import current_app

from ..db import ex, q, setting, setting_int
from .club import ClubError

LIVE_SECONDS = 60
CODE_MINUTES = 10

# Clear, easily named colours, none of them the Vaux red the rest of the app uses.
COLOURS = [("Green", "#23935A"), ("Blue", "#2F6FD6"), ("Purple", "#7B3FC4"), ("Orange", "#E2701F"),
           ("Yellow", "#E9B820"), ("Pink", "#D63F87"), ("Teal", "#11979A")]


def _secret():
    return current_app.config["VS"].SECRET_KEY.encode()


def _h(d, salt):
    digest = hmac.new(_secret(), f"{salt}:{d.isoformat()}".encode(), hashlib.sha256).digest()
    return int.from_bytes(digest[:4], "big")


_EPOCH = date(2026, 1, 1)
_cache = {}


def _index(d):
    """Each day moves 1 to 6 places round the palette from the day before, so it's unpredictable but never repeats."""
    key = (_secret(), d)
    if key in _cache:
        return _cache[key]
    i = _h(_EPOCH, "colour") % len(COLOURS)
    cur = _EPOCH
    # walk forward from the nearest cached day (or the start) so this stays quick
    known = [k[1] for k in _cache if k[0] == key[0] and k[1] <= d]
    if known:
        cur = max(known)
        i = _cache[(key[0], cur)]
    while cur < d:
        cur += timedelta(days=1)
        i = (i + 1 + _h(cur, "colour") % (len(COLOURS) - 1)) % len(COLOURS)
    _cache[key] = i
    return i


def day_colour(d=None):
    """Today's colour. Never the same two days running."""
    d = d or uk_today()
    name, hexv = COLOURS[_index(max(d, _EPOCH))]
    return {"name": name, "hex": hexv, "dark_text": name == "Yellow"}


def uk_today():
    from zoneinfo import ZoneInfo
    return current_app.config.get("TODAY_OVERRIDE") or datetime.now(ZoneInfo("Europe/London")).date()


def code_on():
    return setting("staff_code_on") == "1"


def staff_code(at=None):
    """The 4-digit code for a 10-minute slot (only used when the staff code is switched on)."""
    slot = int((at if at is not None else time.time()) // (CODE_MINUTES * 60))
    digest = hmac.new(_secret(), f"code:{slot}".encode(), hashlib.sha256).digest()
    return f"{int.from_bytes(digest[:4], 'big') % 10000:04d}"


def code_seconds_left(at=None):
    t = at if at is not None else time.time()
    return int(CODE_MINUTES * 60 - t % (CODE_MINUTES * 60))


def use_now(member_id, code):
    """The member is at the bar: use the voucher now. Only an open voucher of their own can be used, once."""
    v = q("SELECT * FROM vouchers WHERE code=? AND member_id=?", (code, member_id), one=True)
    if not v:
        raise ClubError("Voucher not found.")
    if v["status"] != "open":
        raise ClubError("This voucher has already been used or cancelled.")
    # the WHERE status='open' makes a double tap on two phones still use it only once
    n = ex("UPDATE vouchers SET status='used', used_at=datetime('now') WHERE id=? AND status='open'", (v["id"],), rowcount=True)
    if not n:
        raise ClubError("This voucher has already been used.")


def live_seconds_left(v, now=None):
    """How long the live screen still shows. 0 once the minute is up: it never shows again."""
    if v["status"] != "used" or not v["used_at"]:
        return 0
    used = datetime.strptime(v["used_at"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    now = now or datetime.now(timezone.utc)
    return max(0, LIVE_SECONDS - int((now - used).total_seconds()))


# ---- end-of-day check ------------------------------------------------------------------------

def _day_bounds_utc(d):
    from zoneinfo import ZoneInfo
    uk = ZoneInfo("Europe/London")
    start = datetime.combine(d, datetime.min.time()).replace(tzinfo=uk)
    return start.astimezone(timezone.utc), (start + timedelta(days=1)).astimezone(timezone.utc)


def redeemed_pints(d):
    """Pints members redeemed in the app on a UK day."""
    s, e = _day_bounds_utc(d)
    fmt = "%Y-%m-%d %H:%M:%S"
    rows = q("""SELECT quantity, unit_label FROM vouchers WHERE status='used' AND used_at >= ? AND used_at < ?""",
             (s.strftime(fmt), e.strftime(fmt)))
    return sum(r["quantity"] for r in rows if "PINT" in (r["unit_label"] or "").upper())


def rung_in_square(d):
    """Free pints rung through Square on a day: the quantity of the £0 member pint item."""
    from . import leaderboard
    item = setting("free_pint_item").strip().lower()
    s, e = _day_bounds_utc(d)
    total = 0.0
    for o in leaderboard.fetch_orders(s, e):
        for li in o.get("line_items") or []:
            if item and item in f"{li.get('name', '')} {li.get('variation_name', '')}".lower():
                total += float(li.get("quantity") or 0)
    return total


def record_check(d, rung, source):
    ex("""INSERT INTO pint_checks(day, rung, source) VALUES (?,?,?)
          ON CONFLICT(day) DO UPDATE SET rung=excluded.rung, source=excluded.source, checked_at=datetime('now')""",
       (d.isoformat(), float(rung), source))


def check_from_square(d):
    record_check(d, rung_in_square(d), "square")


def recent_checks(days=14):
    today = uk_today()
    stored = {r["day"]: r for r in q("SELECT * FROM pint_checks WHERE day >= ?", ((today - timedelta(days=days)).isoformat(),))}
    out = []
    for i in range(days):
        d = today - timedelta(days=i)
        red = redeemed_pints(d)
        chk = stored.get(d.isoformat())
        if not red and not chk:
            continue
        rung = chk["rung"] if chk else None
        out.append({"day": d, "redeemed": red, "rung": rung, "source": chk["source"] if chk else None,
                    "extra": (rung - red) if rung is not None and rung > red else 0})
    return out


def problems(days=14):
    """Days where more free pints were rung than redeemed: someone is getting pints without a real redemption."""
    return [c for c in recent_checks(days) if c["extra"] > 0]


def nightly(on_date=None):
    """Called by the daily job: check yesterday against Square when Square is connected."""
    if current_app.config["VS"].demo_square:
        return None
    d = (on_date or uk_today()) - timedelta(days=1)
    check_from_square(d)
    return d
