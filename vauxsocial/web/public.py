"""The public Vaux Social website: home, the Vaux Club page and joining."""
from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for

from ..auth import current_member, log_in
from ..db import q, today
from ..services import club, payments

bp = Blueprint("public", __name__)


def public_offers():
    iso = today().isoformat()
    return q("""SELECT * FROM offers WHERE active=1 AND audience IN ('public','both')
                AND (starts_on IS NULL OR starts_on='' OR starts_on <= ?)
                AND (ends_on IS NULL OR ends_on='' OR ends_on >= ?) ORDER BY sort, id""", (iso, iso))


@bp.route("/")
def home():
    return render_template("public/home.html", events=club.upcoming_events()[:3], offers=public_offers())


@bp.route("/club")
def club_page():
    return render_template("public/club.html", rewards=club.live_rewards(), offers=public_offers(),
                           events=club.upcoming_events()[:3])


@bp.route("/join", methods=["GET", "POST"])
def join():
    if current_member():
        return redirect(url_for("member.home"))
    plan = request.values.get("plan", "monthly")
    if request.method == "POST":
        if not request.form.get("agree"):
            flash("Please tick to agree to the membership terms.")
        elif not current_app.config["VS"].demo_payments:
            try:
                return redirect(payments.start_checkout(request.form.get("name"), request.form.get("email"), plan), 303)
            except club.ClubError as e:
                flash(str(e))
        else:
            try:
                mid = club.join(request.form.get("name"), request.form.get("email"), plan)
            except club.ClubError as e:
                flash(str(e))
            else:
                m = q("SELECT * FROM members WHERE id=?", (mid,), one=True)
                log_in(m["email"])
                flash("Welcome to the Vaux Club! Your first credit is ready to use.")
                return redirect(url_for("member.home"))
    return render_template("public/join.html", plan=plan, demo=current_app.config["VS"].demo_payments)


@bp.route("/join/done")
def join_done():
    """Stripe sends new members back here. The webhook creates the member, usually within seconds."""
    email = payments.finished_checkout_email(request.args.get("session_id", "")) if request.args.get("session_id") else None
    if email and q("SELECT 1 FROM members WHERE email=?", (email,), one=True):
        log_in(email)
        flash("Welcome to the Vaux Club! Your first credit is ready to use.")
        return redirect(url_for("member.home"))
    return render_template("public/join_done.html", paid=bool(email))


@bp.route("/terms")
def terms():
    return render_template("public/terms.html")
