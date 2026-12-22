"""Email login links for members and admins. Nobody has a password."""
import secrets
from datetime import datetime, timedelta
from functools import wraps

from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for

from .db import ex, q
from .services.mail import send_login_link

bp = Blueprint("auth", __name__)


def current_email():
    cfg = current_app.config["VS"]
    if cfg.DEV_LOGIN_AS and not session.get("logged_out"):
        return cfg.DEV_LOGIN_AS
    return session.get("email")


def current_member():
    email = current_email()
    if not email:
        return None
    return q("SELECT * FROM members WHERE email=?", (email,), one=True)


def current_admin():
    email = current_email()
    return bool(email) and email in current_app.config["VS"].ADMIN_EMAILS


def member_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if not current_member():
            return redirect(url_for("auth.login", next=request.path))
        return view(*a, **kw)
    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if not current_admin():
            return redirect(url_for("auth.login", next=request.path))
        return view(*a, **kw)
    return wrapped


def log_in(email):
    session.permanent = True
    session["email"] = email.lower()
    session.pop("logged_out", None)


@bp.route("/login", methods=["GET", "POST"])
def login():
    demo_link = None
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        known = q("SELECT 1 FROM members WHERE email=?", (email,), one=True) or email in current_app.config["VS"].ADMIN_EMAILS
        if known:
            token = secrets.token_urlsafe(32)
            ex("INSERT INTO login_tokens(token, email, expires_at) VALUES (?,?,?)",
               (token, email, (datetime.utcnow() + timedelta(minutes=30)).isoformat()))
            link = current_app.config["VS"].BASE_URL + url_for("auth.use_link", token=token, next=request.args.get("next", ""))
            if not send_login_link(email, link):
                # demo mode (no email set up): show the link on this page, on this same address
                demo_link = url_for("auth.use_link", token=token, next=request.args.get("next", ""))
        # Same message either way, so the form doesn't reveal who is a member.
        flash("If that email belongs to a member, a login link is on its way. It works once and lasts 30 minutes.")
    return render_template("public/login.html", demo_link=demo_link)


@bp.route("/login/<token>")
def use_link(token):
    row = q("SELECT * FROM login_tokens WHERE token=?", (token,), one=True)
    if not row or row["used_at"] or row["expires_at"] < datetime.utcnow().isoformat():
        flash("That login link has expired or was already used. Ask for a new one.")
        return redirect(url_for("auth.login"))
    ex("UPDATE login_tokens SET used_at=datetime('now') WHERE token=?", (token,))
    log_in(row["email"])
    nxt = request.args.get("next") or ""
    if not nxt.startswith("/") or nxt.startswith("//"):
        nxt = url_for("admin.dashboard") if row["email"] in current_app.config["VS"].ADMIN_EMAILS and not current_member() else url_for("member.home")
    return redirect(nxt)


@bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    session["logged_out"] = True
    return redirect(url_for("public.home"))
