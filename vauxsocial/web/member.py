"""The member portal: credits, card, rewards, live vouchers, tasting nights, activity and account."""
import base64

import segno
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for

from ..auth import current_member, member_required
from ..db import q, setting, today
from ..services import club, payments
from ..services import redeem as live

bp = Blueprint("member", __name__, url_prefix="/me")


def member_offers():
    iso = today().isoformat()
    return q("""SELECT * FROM offers WHERE active=1 AND audience IN ('members','both')
                AND (starts_on IS NULL OR starts_on='' OR starts_on <= ?)
                AND (ends_on IS NULL OR ends_on='' OR ends_on >= ?) ORDER BY sort, id""", (iso, iso))


def my_bookings(mid):
    return q("""SELECT b.*, e.title, e.starts_at, e.venue FROM bookings b JOIN events e ON e.id=b.event_id
                WHERE b.member_id=? AND b.status='booked' ORDER BY e.starts_at""", (mid,))


@bp.route("/")
@member_required
def home():
    m = current_member()
    open_v = q("SELECT * FROM vouchers WHERE member_id=? AND status='open' ORDER BY id DESC", (m["id"],))
    return render_template("member/home.html", m=m, balance=club.balance(m["id"]), offers=member_offers(),
                           bookings=my_bookings(m["id"]), open_vouchers=open_v)


@bp.route("/card")
@member_required
def card():
    m = current_member()
    svg = segno.make(m["member_no"], error="m").svg_inline(scale=6, dark="#252832", light="#ffffff")
    return render_template("member/card.html", m=m, qr_svg=svg)


@bp.route("/rewards")
@member_required
def rewards():
    m = current_member()
    return render_template("member/rewards.html", m=m, balance=club.balance(m["id"]), rewards=club.live_rewards())


@bp.route("/rewards/<int:reward_id>/redeem", methods=["POST"])
@member_required
def redeem(reward_id):
    try:
        code = club.redeem(current_member(), reward_id)
    except club.ClubError as e:
        flash(str(e))
        return redirect(url_for("member.rewards"))
    return redirect(url_for("member.voucher", code=code))


@bp.route("/voucher/<code>", methods=["GET", "POST"])
@member_required
def voucher(code):
    m = current_member()
    v = q("SELECT * FROM vouchers WHERE code=? AND member_id=?", (code, m["id"]), one=True)
    if not v:
        abort(404)
    if request.method == "POST":
        try:
            if request.form.get("action") == "cancel":
                club.cancel_voucher(m["id"], code)
                flash("Voucher cancelled and your credits are back.")
                return redirect(url_for("member.home"))
            if not request.form.get("at_bar"):
                flash("Tick to confirm you're at the bar first.")
            else:
                live.use_now(m["id"], code)
        except club.ClubError as e:
            flash(str(e))
        return redirect(url_for("member.voucher", code=code))
    secs = live.live_seconds_left(v)
    return render_template("member/voucher.html", m=m, v=v, live=secs, colour=live.day_colour(),
                           code=live.staff_code() if live.code_on() else None,
                           first=(m["name"].split() or [""])[0])


@bp.route("/events")
@member_required
def events():
    m = current_member()
    mine = {b["event_id"]: b for b in my_bookings(m["id"])}
    return render_template("member/events.html", m=m, balance=club.balance(m["id"]), events=club.upcoming_events(), mine=mine)


@bp.route("/events/<int:event_id>/book", methods=["POST"])
@member_required
def book(event_id):
    try:
        club.book(current_member(), event_id)
        flash("You're booked. See you there.")
    except club.ClubError as e:
        flash(str(e))
    return redirect(url_for("member.events"))


@bp.route("/bookings/<int:booking_id>/cancel", methods=["POST"])
@member_required
def cancel_booking(booking_id):
    try:
        club.cancel_booking(current_member()["id"], booking_id)
        flash("Booking cancelled and your credits are back.")
    except club.ClubError as e:
        flash(str(e))
    return redirect(url_for("member.events"))


@bp.route("/activity")
@member_required
def activity():
    m = current_member()
    rows = q("SELECT * FROM credit_ledger WHERE member_id=? ORDER BY id DESC LIMIT 200", (m["id"],))
    pays = q("SELECT * FROM payments WHERE member_id=? ORDER BY id DESC LIMIT 50", (m["id"],))
    orders = q("SELECT * FROM shop_orders WHERE member_id=? ORDER BY id DESC LIMIT 100", (m["id"],))
    saved = sum(o["saved_pence"] for o in orders)
    return render_template("member/activity.html", m=m, rows=rows, pays=pays, orders=orders, saved=saved)


@bp.route("/account", methods=["GET", "POST"])
@member_required
def account():
    m = current_member()
    if request.method == "POST":
        action = request.form.get("action")
        live = not current_app.config["VS"].demo_payments and m["stripe_subscription_id"]
        if action == "news":
            from ..db import ex
            on = 1 if request.form.get("news_ok") else 0
            ex("UPDATE members SET news_ok=? WHERE id=?", (on, m["id"]))
            flash("Email preferences saved.")
            return redirect(url_for("member.account"))
        if action == "billing" and live:
            return redirect(payments.billing_page_url(m), 303)
        if action == "cancel":
            payments.set_cancel(m, True) if live else None
            club.cancel(m["id"])
            flash("Your membership is cancelled. Your credits can be used until it ends.")
        elif action == "undo":
            payments.set_cancel(m, False) if live else None
            club.undo_cancel(m["id"])
            flash("Welcome back. Your membership carries on as before.")
        return redirect(url_for("member.account"))
    return render_template("member/account.html", m=m, balance=club.balance(m["id"]),
                           price=club.plan_price_pence(m["plan"]))


@bp.route("/account/cancel")
@member_required
def confirm_cancel():
    m = current_member()
    return render_template("member/cancel.html", m=m, balance=club.balance(m["id"]))
