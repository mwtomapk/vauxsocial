"""Admin: edit rewards, offers, tasting nights and the club rules; look after members; see redemptions."""
from flask import Blueprint, flash, redirect, render_template, request, url_for

from ..auth import admin_required, current_email
from ..db import ex, q, set_setting, setting
from ..config import DEFAULT_SETTINGS
from ..services import club

bp = Blueprint("admin", __name__, url_prefix="/admin")


def log(action, detail=""):
    ex("INSERT INTO admin_log(by_email, action, detail) VALUES (?,?,?)", (current_email(), action, detail))


def _int(name, default=0):
    try:
        return int(request.form.get(name, default))
    except (TypeError, ValueError):
        return default


@bp.route("/")
@admin_required
def dashboard():
    stats = {
        "active": q("SELECT COUNT(*) c FROM members WHERE status='active'", one=True)["c"],
        "cancelling": q("SELECT COUNT(*) c FROM members WHERE status='cancelling'", one=True)["c"],
        "suspended": q("SELECT COUNT(*) c FROM members WHERE status='suspended'", one=True)["c"],
        "monthly_income": q("""SELECT COALESCE(SUM(CASE WHEN plan='annual' THEN ? / 12.0 ELSE ? END), 0) v FROM members
                               WHERE status IN ('active','cancelling')""",
                            (int(setting("annual_price_pence")), int(setting("monthly_price_pence"))), one=True)["v"],
        "credits_out": q("SELECT COALESCE(SUM(delta),0) c FROM credit_ledger", one=True)["c"],
        "vouchers_30": q("SELECT COUNT(*) c FROM vouchers WHERE status='used' AND used_at >= datetime('now','-30 days')", one=True)["c"],
    }
    pin_default = setting("staff_pin") == DEFAULT_SETTINGS["staff_pin"]
    recent = q("""SELECT v.*, m.name FROM vouchers v JOIN members m ON m.id=v.member_id ORDER BY v.id DESC LIMIT 10""")
    return render_template("admin/dashboard.html", stats=stats, pin_default=pin_default, recent=recent,
                           events=club.upcoming_events()[:5])


# ---- rewards --------------------------------------------------------------------

REWARD_FIELDS = ("title", "description", "unit_label", "staff_note", "starts_on", "ends_on")


@bp.route("/rewards")
@admin_required
def rewards():
    return render_template("admin/rewards.html", rows=q("SELECT * FROM rewards ORDER BY active DESC, sort, id"))


@bp.route("/rewards/new", methods=["GET", "POST"])
@bp.route("/rewards/<int:rid>", methods=["GET", "POST"])
@admin_required
def reward_edit(rid=None):
    row = q("SELECT * FROM rewards WHERE id=?", (rid,), one=True) if rid else None
    if request.method == "POST":
        vals = {f: (request.form.get(f) or "").strip() for f in REWARD_FIELDS}
        cost, qty = _int("credit_cost", 1), _int("quantity", 1)
        if not vals["title"] or cost < 1 or qty < 1:
            flash("A reward needs a title, a cost of at least 1 credit and a quantity of at least 1.")
        else:
            args = (vals["title"], vals["description"], cost, qty, vals["unit_label"] or "ITEMS", vals["staff_note"],
                    1 if request.form.get("active") else 0, vals["starts_on"] or None, vals["ends_on"] or None,
                    _int("sort"), current_email())
            if row:
                ex("""UPDATE rewards SET title=?, description=?, credit_cost=?, quantity=?, unit_label=?, staff_note=?,
                      active=?, starts_on=?, ends_on=?, sort=?, updated_by=?, updated_at=datetime('now') WHERE id=?""", args + (rid,))
                log("reward updated", vals["title"])
            else:
                ex("""INSERT INTO rewards(title, description, credit_cost, quantity, unit_label, staff_note, active, starts_on,
                      ends_on, sort, updated_by, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,datetime('now'))""", args)
                log("reward added", vals["title"])
            flash("Reward saved. Members see the change straight away.")
            return redirect(url_for("admin.rewards"))
    return render_template("admin/reward_edit.html", row=row)


# ---- offers -----------------------------------------------------------------------

@bp.route("/offers")
@admin_required
def offers():
    return render_template("admin/offers.html", rows=q("SELECT * FROM offers ORDER BY active DESC, sort, id"))


@bp.route("/offers/new", methods=["GET", "POST"])
@bp.route("/offers/<int:oid>", methods=["GET", "POST"])
@admin_required
def offer_edit(oid=None):
    row = q("SELECT * FROM offers WHERE id=?", (oid,), one=True) if oid else None
    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        audience = request.form.get("audience") if request.form.get("audience") in ("members", "public", "both") else "members"
        if not title:
            flash("An offer needs a title.")
        else:
            args = (title, (request.form.get("body") or "").strip(), audience, 1 if request.form.get("active") else 0,
                    request.form.get("starts_on") or None, request.form.get("ends_on") or None, _int("sort"), current_email())
            if row:
                ex("""UPDATE offers SET title=?, body=?, audience=?, active=?, starts_on=?, ends_on=?, sort=?, updated_by=?,
                      updated_at=datetime('now') WHERE id=?""", args + (oid,))
                log("offer updated", title)
            else:
                ex("""INSERT INTO offers(title, body, audience, active, starts_on, ends_on, sort, updated_by, updated_at)
                      VALUES (?,?,?,?,?,?,?,?,datetime('now'))""", args)
                log("offer added", title)
            flash("Offer saved.")
            return redirect(url_for("admin.offers"))
    return render_template("admin/offer_edit.html", row=row)


# ---- tasting nights -------------------------------------------------------------------

@bp.route("/events")
@admin_required
def events():
    rows = q("""SELECT e.*, (SELECT COUNT(*) FROM bookings b WHERE b.event_id=e.id AND b.status='booked') AS booked
                FROM events e ORDER BY e.starts_at DESC""")
    return render_template("admin/events.html", rows=rows)


@bp.route("/events/new", methods=["GET", "POST"])
@bp.route("/events/<int:eid>", methods=["GET", "POST"])
@admin_required
def event_edit(eid=None):
    row = q("SELECT * FROM events WHERE id=?", (eid,), one=True) if eid else None
    guests = q("""SELECT b.*, m.name, m.member_no FROM bookings b JOIN members m ON m.id=b.member_id
                  WHERE b.event_id=? AND b.status='booked' ORDER BY m.name""", (eid,)) if eid else []
    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        day, time = request.form.get("date") or "", request.form.get("time") or "19:00"
        if not title or not day:
            flash("A tasting night needs a title and a date.")
        else:
            price = request.form.get("public_price") or ""
            args = (title, (request.form.get("description") or "").strip(), f"{day} {time}",
                    (request.form.get("venue") or "Vaux Social").strip(), _int("seats", 40), _int("credit_cost", 3),
                    int(round(float(price) * 100)) if price else None, 1 if request.form.get("active") else 0, current_email())
            if row:
                ex("""UPDATE events SET title=?, description=?, starts_at=?, venue=?, seats=?, credit_cost=?, public_price_pence=?,
                      active=?, updated_by=?, updated_at=datetime('now') WHERE id=?""", args + (eid,))
                log("event updated", title)
            else:
                ex("""INSERT INTO events(title, description, starts_at, venue, seats, credit_cost, public_price_pence, active,
                      updated_by, updated_at) VALUES (?,?,?,?,?,?,?,?,?,datetime('now'))""", args)
                log("event added", title)
            flash("Tasting night saved.")
            return redirect(url_for("admin.events"))
    return render_template("admin/event_edit.html", row=row, guests=guests)


# ---- settings -------------------------------------------------------------------------

SETTING_FIELDS = [
    ("club_name", "Club name", "text"),
    ("monthly_price_pence", "Monthly price (pence)", "number"),
    ("annual_price_pence", "Yearly price (pence)", "number"),
    ("credits_per_month", "Credits per month", "number"),
    ("discount_pct", "Member discount (%)", "number"),
    ("welcome_gift", "Welcome gift", "text"),
    ("pints_per_credit_note", "How you describe a credit", "text"),
    ("booking_cancel_hours", "Bookings can be cancelled up to (hours before)", "number"),
    ("staff_pin", "Staff PIN for marking vouchers used", "text"),
]


@bp.route("/settings", methods=["GET", "POST"])
@admin_required
def settings():
    if request.method == "POST":
        for key, _label, kind in SETTING_FIELDS:
            val = (request.form.get(key) or "").strip()
            if kind == "number" and not val.isdigit():
                flash(f"{_label} must be a whole number. Nothing was saved.")
                return redirect(url_for("admin.settings"))
            if key == "staff_pin" and (not val.isdigit() or len(val) < 4):
                flash("The staff PIN must be at least 4 digits. Nothing was saved.")
                return redirect(url_for("admin.settings"))
        for key, _label, _kind in SETTING_FIELDS:
            set_setting(key, request.form.get(key).strip())
        set_setting("join_open", "1" if request.form.get("join_open") else "0")
        log("settings updated")
        flash("Settings saved. Price changes apply to new members and future payments.")
        return redirect(url_for("admin.settings"))
    return render_template("admin/settings.html", fields=SETTING_FIELDS)


# ---- members ---------------------------------------------------------------------------

@bp.route("/members")
@admin_required
def members():
    term = (request.args.get("q") or "").strip()
    like = f"%{term}%"
    rows = q("""SELECT m.*, (SELECT COALESCE(SUM(delta),0) FROM credit_ledger c WHERE c.member_id=m.id) AS bal
                FROM members m WHERE (?='' OR m.name LIKE ? OR m.email LIKE ? OR m.member_no LIKE ?)
                ORDER BY m.id DESC LIMIT 500""", (term, like, like, like))
    return render_template("admin/members.html", rows=rows, term=term)


@bp.route("/members/<int:mid>", methods=["GET", "POST"])
@admin_required
def member(mid):
    m = q("SELECT * FROM members WHERE id=?", (mid,), one=True)
    if not m:
        return redirect(url_for("admin.members"))
    if request.method == "POST":
        action = request.form.get("action")
        if action == "adjust":
            delta, reason = _int("delta"), (request.form.get("reason") or "").strip()
            if not delta or not reason:
                flash("Give a number of credits (use a minus sign to take away) and a reason.")
            else:
                club.add_credits(mid, delta, f"Adjusted by staff: {reason}", by_email=current_email())
                log("credits adjusted", f"{m['member_no']} {delta:+d} {reason}")
                flash("Credits adjusted.")
        elif action == "welcome":
            ex("UPDATE members SET welcome_given=1 WHERE id=?", (mid,))
            log("welcome gift given", m["member_no"])
            flash("Welcome gift marked as given.")
        return redirect(url_for("admin.member", mid=mid))
    ledger = q("SELECT * FROM credit_ledger WHERE member_id=? ORDER BY id DESC LIMIT 100", (mid,))
    pays = q("SELECT * FROM payments WHERE member_id=? ORDER BY id DESC LIMIT 50", (mid,))
    return render_template("admin/member.html", m=m, balance=club.balance(mid), ledger=ledger, pays=pays)


@bp.route("/redemptions")
@admin_required
def redemptions():
    rows = q("""SELECT v.*, m.name, m.member_no FROM vouchers v JOIN members m ON m.id=v.member_id
                ORDER BY v.id DESC LIMIT 300""")
    return render_template("admin/redemptions.html", rows=rows)


@bp.route("/log")
@admin_required
def changes():
    return render_template("admin/log.html", rows=q("SELECT * FROM admin_log ORDER BY id DESC LIMIT 300"))
