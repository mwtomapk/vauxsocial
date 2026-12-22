"""The screen behind the bar. Opened on a Fire TV Stick (or any browser) with a secret link from Admin,
so nobody needs to log in on the TV. The page polls /tv/<key>/data every 20 seconds."""
import segno
from flask import Blueprint, abort, jsonify, render_template, url_for

from ..db import setting
from ..services import leaderboard

bp = Blueprint("tv", __name__, url_prefix="/tv")


def _check(key):
    if not setting("tv_key") or key != setting("tv_key"):
        abort(404)


@bp.route("/<key>")
def screen(key):
    _check(key)
    join = url_for("public.club_page", _external=True)
    qr = segno.make(join, error="m").svg_inline(scale=10, dark="#252832", light="#ffffff")
    return render_template("tv.html", key=key, join_qr=qr, join_url=join.split("://", 1)[-1])


@bp.route("/<key>/data")
def data(key):
    _check(key)
    from flask import current_app
    if current_app.config["VS"].demo_square:   # no scheduler needed to try the screen out
        leaderboard.tick()
    return jsonify(leaderboard.board())


# ---- staff page: today's colour (and code, if switched on) -------------------------------------------

@bp.route("/staff/<key>")
def staff(key):
    from ..services import redeem
    if not setting("staff_key") or key != setting("staff_key"):
        abort(404)
    import time
    now = time.time()
    return render_template("staff.html", colour=redeem.day_colour(), code_on=redeem.code_on(),
                           code=redeem.staff_code(now), prev=redeem.staff_code(now - redeem.CODE_MINUTES * 60),
                           refresh=min(60, redeem.code_seconds_left(now) + 1),
                           redeemed=redeem.redeemed_pints(redeem.uk_today()))
