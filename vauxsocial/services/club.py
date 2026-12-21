"""The membership rules: joining, payments, credits, rewards, vouchers and bookings.

Credits only ever come from a cleared payment or an admin adjustment, and every change is a line
in credit_ledger, so the balance can always be explained.
"""
import secrets
from datetime import datetime, timedelta

from dateutil.relativedelta import relativedelta

from ..db import ex, q, setting, setting_int, today


class ClubError(Exception):
    """A rule stopped the action. The message is safe to show to the member."""


# ---- credits -------------------------------------------------------------

def balance(member_id):
    row = q("SELECT COALESCE(SUM(delta), 0) AS b FROM credit_ledger WHERE member_id=?", (member_id,), one=True)
    return row["b"]


def add_credits(member_id, delta, reason, ref=None, by_email=None):
    if delta == 0:
        return
    ex("INSERT INTO credit_ledger(member_id, delta, reason, ref, by_email) VALUES (?,?,?,?,?)",
       (member_id, delta, reason, ref, by_email))


# ---- joining and billing ---------------------------------------------------

def _member_no(member_id):
    return f"VC{member_id:04d}"


def join(name, email, plan):
    """Create a member and take the first payment. In demo mode the payment always succeeds."""
    name, email = (name or "").strip(), (email or "").strip().lower()
    if not name or "@" not in email:
        raise ClubError("Please give your name and a valid email address.")
    if plan not in ("monthly", "annual"):
        raise ClubError("Please choose monthly or yearly.")
    if setting("join_open") != "1":
        raise ClubError("Joining is closed at the moment.")
    if q("SELECT 1 FROM members WHERE email=?", (email,), one=True):
        raise ClubError("That email address is already a member. Log in instead.")
    d = today()
    mid = ex("INSERT INTO members(name, email, plan, joined_on) VALUES (?,?,?,?)", (name, email, plan, d.isoformat()))
    ex("UPDATE members SET member_no=? WHERE id=?", (_member_no(mid), mid))
    take_payment(mid, d)
    return mid


def plan_price_pence(plan):
    return setting_int("annual_price_pence" if plan == "annual" else "monthly_price_pence")


def take_payment(member_id, on_date, ok=True, provider_ref=None):
    """Record a payment. A paid one moves the next payment date and releases this month's credit."""
    m = q("SELECT * FROM members WHERE id=?", (member_id,), one=True)
    amount = plan_price_pence(m["plan"])
    ex("INSERT INTO payments(member_id, amount_pence, plan, status, provider_ref) VALUES (?,?,?,?,?)",
       (member_id, amount, m["plan"], "paid" if ok else "failed", provider_ref))
    if not ok:
        ex("UPDATE members SET status='suspended' WHERE id=?", (member_id,))
        return False
    step = relativedelta(years=1) if m["plan"] == "annual" else relativedelta(months=1)
    ex("UPDATE members SET status=CASE WHEN status='suspended' THEN 'active' ELSE status END, next_payment_on=? WHERE id=?",
       ((on_date + step).isoformat(), member_id))
    if not m["next_credit_on"]:
        grant_monthly_credit(member_id, on_date)
    return True


def grant_monthly_credit(member_id, on_date):
    n = setting_int("credits_per_month")
    add_credits(member_id, n, "Monthly credit", ref=on_date.isoformat())
    ex("UPDATE members SET next_credit_on=? WHERE id=?", ((on_date + relativedelta(months=1)).isoformat(), member_id))


def run_daily(on_date=None, take_payments=True):
    """Daily job: take due payments (demo only; Stripe takes them when live), release monthly credits,
    end cancelled memberships."""
    d = on_date or today()
    iso = d.isoformat()
    done = {"payments": 0, "credits": 0, "ended": 0}
    for m in q("SELECT * FROM members WHERE status='cancelling' AND ends_on <= ?", (iso,)):
        ex("UPDATE members SET status='lapsed' WHERE id=?", (m["id"],))
        b = balance(m["id"])
        if b > 0:
            add_credits(m["id"], -b, "Unused credits lost when membership ended")
        done["ended"] += 1
    for m in q("SELECT * FROM members WHERE status='active' AND next_payment_on <= ?", (iso,)) if take_payments else []:
        take_payment(m["id"], d)
        done["payments"] += 1
    for m in q("SELECT * FROM members WHERE status IN ('active','cancelling') AND next_credit_on <= ?", (iso,)):
        # Annual members get their credit monthly too; a monthly member's credit waits for the payment.
        if m["plan"] == "monthly" and m["next_payment_on"] and m["next_payment_on"] <= iso:
            continue
        grant_monthly_credit(m["id"], d)
        done["credits"] += 1
    return done


def cancel(member_id):
    m = q("SELECT * FROM members WHERE id=?", (member_id,), one=True)
    if m["status"] not in ("active", "suspended"):
        return
    ends = m["next_payment_on"] or today().isoformat()
    ex("UPDATE members SET status='cancelling', ends_on=? WHERE id=?", (ends, member_id))


def undo_cancel(member_id):
    ex("UPDATE members SET status='active', ends_on=NULL WHERE id=? AND status='cancelling'", (member_id,))


def can_use(m):
    return m["status"] in ("active", "cancelling")


# ---- rewards and vouchers ---------------------------------------------------

def live_rewards():
    iso = today().isoformat()
    return q("""SELECT * FROM rewards WHERE active=1
                AND (starts_on IS NULL OR starts_on='' OR starts_on <= ?)
                AND (ends_on IS NULL OR ends_on='' OR ends_on >= ?)
                ORDER BY sort, id""", (iso, iso))


def redeem(member, reward_id):
    if not can_use(member):
        raise ClubError("Your membership isn't active, so credits can't be used right now.")
    r = next((r for r in live_rewards() if r["id"] == int(reward_id)), None)
    if not r:
        raise ClubError("That reward isn't available any more.")
    if balance(member["id"]) < r["credit_cost"]:
        raise ClubError(f"You need {r['credit_cost']} credits for {r['title']}.")
    code = secrets.token_hex(4).upper()
    vid = ex("""INSERT INTO vouchers(code, member_id, reward_id, title, quantity, unit_label, staff_note, credits)
                VALUES (?,?,?,?,?,?,?,?)""",
             (code, member["id"], r["id"], r["title"], r["quantity"], r["unit_label"], r["staff_note"], r["credit_cost"]))
    add_credits(member["id"], -r["credit_cost"], f"Redeemed: {r['title']}", ref=f"voucher:{code}")
    return code


def mark_used(code, pin):
    v = q("SELECT * FROM vouchers WHERE code=?", (code,), one=True)
    if not v or v["status"] != "open":
        raise ClubError("This voucher has already been used or cancelled.")
    if (pin or "").strip() != setting("staff_pin"):
        raise ClubError("Wrong staff PIN.")
    ex("UPDATE vouchers SET status='used', used_at=datetime('now') WHERE id=?", (v["id"],))


def cancel_voucher(member_id, code):
    v = q("SELECT * FROM vouchers WHERE code=? AND member_id=?", (code, member_id), one=True)
    if not v or v["status"] != "open":
        raise ClubError("Only an unused voucher can be cancelled.")
    ex("UPDATE vouchers SET status='cancelled' WHERE id=?", (v["id"],))
    add_credits(member_id, v["credits"], f"Voucher cancelled: {v['title']}", ref=f"voucher:{code}")


# ---- events ------------------------------------------------------------------

def upcoming_events():
    now = datetime.combine(today(), datetime.min.time()).strftime("%Y-%m-%d %H:%M")
    return q("""SELECT e.*, (SELECT COUNT(*) FROM bookings b WHERE b.event_id=e.id AND b.status='booked') AS booked
                FROM events e WHERE e.active=1 AND e.starts_at >= ? ORDER BY e.starts_at""", (now,))


def book(member, event_id):
    if not can_use(member):
        raise ClubError("Your membership isn't active, so you can't book right now.")
    e = next((e for e in upcoming_events() if e["id"] == int(event_id)), None)
    if not e:
        raise ClubError("That event isn't open for booking.")
    if q("SELECT 1 FROM bookings WHERE event_id=? AND member_id=? AND status='booked'", (e["id"], member["id"]), one=True):
        raise ClubError("You're already booked on this one.")
    if e["booked"] >= e["seats"]:
        raise ClubError("Sorry, that night is full.")
    if balance(member["id"]) < e["credit_cost"]:
        raise ClubError(f"You need {e['credit_cost']} credits to book.")
    bid = ex("INSERT INTO bookings(event_id, member_id, credits) VALUES (?,?,?)", (e["id"], member["id"], e["credit_cost"]))
    add_credits(member["id"], -e["credit_cost"], f"Booked: {e['title']}", ref=f"booking:{bid}")
    return bid


def cancel_booking(member_id, booking_id):
    b = q("""SELECT b.*, e.starts_at, e.title FROM bookings b JOIN events e ON e.id=b.event_id
             WHERE b.id=? AND b.member_id=? AND b.status='booked'""", (booking_id, member_id), one=True)
    if not b:
        raise ClubError("Booking not found.")
    start = datetime.strptime(b["starts_at"], "%Y-%m-%d %H:%M")
    hours = setting_int("booking_cancel_hours")
    if datetime.combine(today(), datetime.now().time()) > start - timedelta(hours=hours):
        raise ClubError(f"Bookings can only be cancelled up to {hours} hours before the night.")
    ex("UPDATE bookings SET status='cancelled', cancelled_at=datetime('now') WHERE id=?", (b["id"],))
    add_credits(member_id, b["credits"], f"Booking cancelled: {b['title']}", ref=f"booking:{b['id']}")
