"""Vaux Social website and Vaux Club membership: Flask application factory."""
import secrets
from datetime import timedelta

import click
from flask import Flask, abort, request, session

from . import db as dbmod
from .config import Config


def create_app(cfg=None):
    app = Flask(__name__)
    cfg = cfg or Config()
    app.config["VS"] = cfg
    app.config["SECRET_KEY"] = cfg.SECRET_KEY
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=180)
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["SESSION_COOKIE_SECURE"] = cfg.BASE_URL.startswith("https://")

    conn = dbmod.connect(cfg.DATABASE_PATH)
    dbmod.init_schema(conn)
    conn.close()
    app.teardown_appcontext(dbmod.close_db)

    _csrf(app)

    from .auth import bp as auth_bp
    from .web.public import bp as public_bp
    from .web.member import bp as member_bp
    from .web.admin import bp as admin_bp
    from .web.stripe_hook import bp as stripe_bp
    from .web.shopify_hook import bp as shopify_bp
    from .web.tv import bp as tv_bp
    for bp in (auth_bp, public_bp, member_bp, admin_bp, stripe_bp, shopify_bp, tv_bp):
        app.register_blueprint(bp)

    _filters(app)
    _cli(app)
    if cfg.SCHEDULER and not app.config.get("TESTING"):
        from .services import scheduler
        scheduler.start(app)
    return app


def _csrf(app):
    @app.route("/healthz")
    def healthz():
        """For Render's health check: answers even when the test-site password is on."""
        return "ok"

    @app.before_request
    def _site_password():
        """A locked test site: any user name, this password. Webhooks and the secret TV/staff links still work without it."""
        pw = app.config["VS"].SITE_PASSWORD
        if not pw or request.endpoint in ("stripe_hook.webhook", "shopify_hook.orders", "static", "healthz") \
                or (request.endpoint or "").startswith("tv."):
            return None
        auth = request.authorization
        if auth and secrets.compare_digest((auth.password or "").encode(), pw.encode()):
            return None
        from flask import Response
        return Response("This is the Vaux Social test site. Ask Michael for the password.", 401,
                        {"WWW-Authenticate": 'Basic realm="Vaux Social test site"'})

    @app.before_request
    def _check():
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(16)
        if request.method == "POST" and request.endpoint not in ("stripe_hook.webhook", "shopify_hook.orders") and not app.config.get("TESTING_NO_CSRF"):
            if request.form.get("csrf") != session.get("csrf"):
                abort(400, "This form has expired. Go back, refresh the page and try again.")

    @app.context_processor
    def _inject():
        from .auth import current_admin, current_member
        return {"csrf": session.get("csrf", ""), "me": current_member(), "is_admin": current_admin(),
                "setting": dbmod.setting, "cfg": app.config["VS"]}


def _filters(app):
    @app.template_filter("money")
    def money(pence):
        pence = int(pence or 0)
        return f"£{pence // 100}" if pence % 100 == 0 else f"£{pence / 100:.2f}"

    @app.template_filter("nicedate")
    def nicedate(value):
        from datetime import datetime
        if not value:
            return ""
        s = str(value)
        try:
            d = datetime.strptime(s[:16], "%Y-%m-%d %H:%M") if len(s) > 10 else datetime.strptime(s[:10], "%Y-%m-%d")
        except ValueError:
            return s
        out = d.strftime("%a %-d %b %Y")
        if len(s) > 10 and (d.hour or d.minute):
            out += " · " + d.strftime("%-I:%M%p").lower().replace(":00", "")
        return out


def _cli(app):
    @app.cli.command("daily")
    def daily():
        """Take due payments (demo), release monthly credits and end cancelled memberships."""
        from .services import club
        click.echo(club.run_daily(take_payments=app.config["VS"].demo_payments))

    @app.cli.command("demo-data")
    def demo_data():
        """Add a made-up member and some tasting nights so every page has something to show."""
        from .services import demo
        click.echo(demo.load())
