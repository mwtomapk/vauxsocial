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
    from ..services import redeem
    pint_problems = redeem.problems()
    recent = q("""SELECT v.*, m.name FROM vouchers v JOIN members m ON m.id=v.member_id ORDER BY v.id DESC LIMIT 10""")
    return render_template("admin/dashboard.html", stats=stats, pint_problems=pint_problems, recent=recent,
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
    ("free_pint_item", "Name of the £0 free-pint item in Square (for the end-of-day check)", "text"),
    ("whatsapp_url", "WhatsApp Channel link (optional)", "url"),
    ("pint_words", "Leaderboard: words in a Square item name that mean a pint (comma separated)", "text"),
    ("half_words", "Leaderboard: words that mean a half (counts as 0.5)", "text"),
    ("member_discount_name", "Leaderboard: name of the members' discount in Square", "text"),
    ("pint_value_pence", "Leaderboard: value of a credit pint for the savings figure (pence)", "number"),
]


@bp.route("/settings", methods=["GET", "POST"])
@admin_required
def settings():
    if request.method == "POST":
        for key, _label, kind in SETTING_FIELDS:
            val = (request.form.get(key) or "").strip()
            if kind == "url" and val and not val.startswith("https://"):
                flash("The WhatsApp link must start with https://. Nothing was saved.")
                return redirect(url_for("admin.settings"))
            if kind == "number" and not val.isdigit():
                flash(f"{_label} must be a whole number. Nothing was saved.")
                return redirect(url_for("admin.settings"))
        old_pct = setting("discount_pct")
        for key, _label, _kind in SETTING_FIELDS:
            set_setting(key, (request.form.get(key) or "").strip())
        if setting("discount_pct") != old_pct:
            _update_codes_in_background()
        set_setting("join_open", "1" if request.form.get("join_open") else "0")
        set_setting("staff_code_on", "1" if request.form.get("staff_code_on") else "0")
        log("settings updated")
        flash("Settings saved. Price changes apply to new members and future payments.")
        return redirect(url_for("admin.settings"))
    return render_template("admin/settings.html", fields=SETTING_FIELDS)


def _update_codes_in_background():
    import threading
    from flask import current_app
    from ..services import shopify
    app = current_app._get_current_object()

    def run():
        with app.app_context():
            try:
                app.logger.info("Updated %s webshop codes", shopify.update_all_percentages())
            except Exception:
                app.logger.exception("Updating webshop codes failed")
    threading.Thread(target=run, daemon=True).start()


# ---- messages ------------------------------------------------------------------------------

AUDIENCES = [("all", "All members who want news and offers"),
             ("credits", "Members with unused credits (who want news and offers)"),
             ("lapsed", "Former members (who want news and offers)")]


def audience_rows(audience):
    if audience.startswith("event:"):
        return q("""SELECT m.* FROM members m JOIN bookings b ON b.member_id=m.id
                    WHERE b.event_id=? AND b.status='booked'""", (int(audience.split(":")[1]),)), False
    base = "SELECT m.* FROM members m WHERE m.news_ok=1 AND "
    if audience == "credits":
        return q(base + "m.status IN ('active','cancelling') AND (SELECT COALESCE(SUM(delta),0) FROM credit_ledger c WHERE c.member_id=m.id) > 0"), True
    if audience == "lapsed":
        return q(base + "m.status='lapsed'"), True
    return q(base + "m.status IN ('active','cancelling')"), True


@bp.route("/messages", methods=["GET", "POST"])
@admin_required
def messages():
    from ..services import mail
    events = club.upcoming_events()
    if request.method == "POST":
        subject, body = (request.form.get("subject") or "").strip(), (request.form.get("body") or "").strip()
        audience = request.form.get("audience") or "all"
        rows, is_news = audience_rows(audience)
        if not subject or not body:
            flash("A message needs a subject and some text.")
        elif request.form.get("confirm") != "yes":
            flash(f"Tick the box to confirm sending to {len(rows)} member{'' if len(rows) == 1 else 's'}.")
        else:
            mid = ex("INSERT INTO messages(subject, body, audience, by_email) VALUES (?,?,?,?)",
                     (subject, body, audience, current_email()))
            sent = sum(1 for m in rows if mail.to_member(m, "news" if is_news else "event", subject, body,
                                                         news=is_news, message_id=mid) != "skipped")
            ex("UPDATE messages SET sent_count=? WHERE id=?", (sent, mid))
            log("message sent", f"{subject} → {sent}")
            flash(f"Sent to {sent} member{'' if sent == 1 else 's'}." + (" (Demo mode: stored here, not emailed.)" if current_app_demo() else ""))
            return redirect(url_for("admin.messages"))
    counts = {k: len(audience_rows(k)[0]) for k, _ in AUDIENCES}
    for e in events:
        counts[f"event:{e['id']}"] = e["booked"]
    return render_template("admin/messages.html", audiences=AUDIENCES, events=events, counts=counts,
                           history=q("SELECT * FROM messages ORDER BY id DESC LIMIT 50"),
                           recent=q("SELECT * FROM emails ORDER BY id DESC LIMIT 30"))


def current_app_demo():
    from flask import current_app
    return current_app.config["VS"].demo_mail


@bp.route("/emails/<int:eid>")
@admin_required
def email_view(eid):
    return render_template("admin/email.html", e=q("SELECT * FROM emails WHERE id=?", (eid,), one=True))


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
        elif action == "code":
            from ..services import shopify
            try:
                shopify.ensure_code(m)
                flash("Webshop code checked and switched on.")
            except shopify.ShopifyError as e:
                flash(f"Shopify said: {e}")
        elif action == "welcome":
            ex("UPDATE members SET welcome_given=1 WHERE id=?", (mid,))
            log("welcome gift given", m["member_no"])
            flash("Welcome gift marked as given.")
        return redirect(url_for("admin.member", mid=mid))
    ledger = q("SELECT * FROM credit_ledger WHERE member_id=? ORDER BY id DESC LIMIT 100", (mid,))
    pays = q("SELECT * FROM payments WHERE member_id=? ORDER BY id DESC LIMIT 50", (mid,))
    orders = q("SELECT * FROM shop_orders WHERE member_id=? ORDER BY id DESC LIMIT 50", (mid,))
    return render_template("admin/member.html", m=m, balance=club.balance(mid), ledger=ledger, pays=pays, orders=orders)


@bp.route("/redemptions", methods=["GET", "POST"])
@admin_required
def redemptions():
    import secrets
    from datetime import date as _date
    from ..services import redeem, leaderboard
    if request.method == "POST":
        action = request.form.get("action")
        try:
            day = _date.fromisoformat(request.form.get("day") or "")
        except ValueError:
            day = None
        if action == "typed" and day:
            try:
                rung = float(request.form.get("rung") or "")
            except ValueError:
                flash("Type the number of free pints rung in Square.")
                return redirect(url_for("admin.redemptions"))
            redeem.record_check(day, rung, "typed")
            log("pint check typed", f"{day} {rung:g}")
            flash("Saved.")
        elif action == "square" and day:
            try:
                redeem.check_from_square(day)
                flash("Checked against Square.")
            except leaderboard.SquareError as e:
                flash(str(e))
        elif action == "newkey":
            set_setting("staff_key", secrets.token_urlsafe(9))
            log("staff link changed")
            flash("New staff page link made. The old link stops working.")
        return redirect(url_for("admin.redemptions"))
    if not setting("staff_key"):
        set_setting("staff_key", secrets.token_urlsafe(9))
    rows = q("""SELECT v.*, m.name, m.member_no FROM vouchers v JOIN members m ON m.id=v.member_id
                ORDER BY v.id DESC LIMIT 300""")
    return render_template("admin/redemptions.html", rows=rows, checks=redeem.recent_checks(),
                           colour=redeem.day_colour(), code_on=redeem.code_on(),
                           staff_url=url_for("tv.staff", key=setting("staff_key"), _external=True))


@bp.route("/log")
@admin_required
def changes():
    return render_template("admin/log.html", rows=q("SELECT * FROM admin_log ORDER BY id DESC LIMIT 300"))


# ---- pint leaderboard -----------------------------------------------------------------------

@bp.route("/leaderboard", methods=["GET", "POST"])
@admin_required
def leaderboard():
    import secrets
    from ..services import leaderboard as lb
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add":
            opp = (request.form.get("opponent") or "").strip()
            d = (request.form.get("match_date") or "").strip()
            pints = (request.form.get("pints") or "").strip()
            if not opp or len(d) != 10:
                flash("Give the opponent and the date.")
                return redirect(url_for("admin.leaderboard"))
            ex("""INSERT INTO fixtures(opponent, match_date, count_from, count_to, pints, manual)
                  VALUES (?,?,?,?,?,?)""",
               (opp, d, request.form.get("count_from") or "10:00", request.form.get("count_to") or "23:59",
                float(pints) if pints else 0, 1 if pints else 0))
            log("fixture added", f"{opp} {d}")
            flash(f"{opp} added." + (" Pints entered by hand." if pints else " It will count from Square on the day."))
        elif action == "delete":
            ex("DELETE FROM fixtures WHERE id=?", (_int("id"),))
            log("fixture deleted", str(_int("id")))
        elif action == "refresh":
            fx = q("SELECT * FROM fixtures WHERE id=?", (_int("id"),), one=True)
            try:
                lb.refresh(dict(fx, manual=0)) if fx else None
                flash("Recounted from Square.")
            except lb.SquareError as e:
                flash(str(e))
        elif action == "newkey":
            set_setting("tv_key", secrets.token_urlsafe(9))
            log("tv link changed")
            flash("New screen link made. The old link stops working.")
        return redirect(url_for("admin.leaderboard"))
    if not setting("tv_key"):
        set_setting("tv_key", secrets.token_urlsafe(9))
    fixtures = q("SELECT * FROM fixtures ORDER BY match_date DESC")
    return render_template("admin/leaderboard.html", fixtures=fixtures,
                           tv_url=url_for("tv.screen", key=setting("tv_key"), _external=True))
