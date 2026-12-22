from datetime import date, datetime, timedelta, timezone

import pytest

from vauxsocial import create_app
from vauxsocial.config import Config
from vauxsocial.db import ex, q, set_setting
from vauxsocial.services import club, redeem


@pytest.fixture
def app(tmp_path):
    cfg = Config(DATABASE_PATH=str(tmp_path / "t.sqlite3"), ADMIN_EMAILS=["boss@vaux.beer"], DEV_LOGIN_AS="",
                 SECRET_KEY="test", STRIPE_SECRET_KEY="", RESEND_API_KEY="", SCHEDULER=False)
    app = create_app(cfg)
    app.config.update(TESTING=True, TESTING_NO_CSRF=True, TODAY_OVERRIDE=date(2027, 1, 10))
    return app


def member_with_voucher(app):
    with app.app_context():
        club.join("Sam Robson", "sam@example.com", "monthly")
        m = q("SELECT * FROM members", one=True)
        rid = q("SELECT id FROM rewards WHERE title='2 pints'", one=True)["id"]
        return m, club.redeem(m, rid)


def test_colour_changes_every_day_and_is_never_repeated(app):
    with app.app_context():
        days = [date(2027, 1, 1) + timedelta(days=i) for i in range(60)]
        cols = [redeem.day_colour(d)["name"] for d in days]
        assert all(a != b for a, b in zip(cols, cols[1:]))
        assert redeem.day_colour(days[5]) == redeem.day_colour(days[5])
        assert len(set(cols)) > 3


def test_code_is_four_digits_and_rotates(app):
    with app.app_context():
        a, b = redeem.staff_code(1_000_000), redeem.staff_code(1_000_000 + 600)
        assert len(a) == 4 and a.isdigit()
        assert a != b or redeem.staff_code(1_000_000 + 1200) != a


def test_live_screen_lasts_one_minute(app):
    m, code = member_with_voucher(app)
    with app.app_context():
        redeem.use_now(m["id"], code)
        v = q("SELECT * FROM vouchers WHERE code=?", (code,), one=True)
        used = datetime.strptime(v["used_at"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        assert redeem.live_seconds_left(v, used + timedelta(seconds=10)) == 50
        assert redeem.live_seconds_left(v, used + timedelta(seconds=61)) == 0


def test_someone_elses_voucher_cannot_be_used(app):
    m, code = member_with_voucher(app)
    with app.app_context():
        with pytest.raises(club.ClubError):
            redeem.use_now(m["id"] + 1, code)


def test_daily_check_flags_more_rung_than_redeemed(app):
    m, code = member_with_voucher(app)
    with app.app_context():
        redeem.use_now(m["id"], code)
        today = redeem.uk_today()
        ex("UPDATE vouchers SET used_at=? WHERE code=?", (f"{today.isoformat()} 13:00:00", code))
        redeem.record_check(today, 2, "typed")
        assert redeem.problems() == []
        redeem.record_check(today, 5, "typed")
        p = redeem.problems()
        assert len(p) == 1 and p[0]["extra"] == 3 and p[0]["redeemed"] == 2


def test_square_count_of_the_free_pint_item(app, monkeypatch):
    from vauxsocial.services import leaderboard
    with app.app_context():
        monkeypatch.setattr(leaderboard, "fetch_orders", lambda s, e: [
            {"line_items": [{"name": "Vaux Club pint", "quantity": "2"}, {"name": "Lager", "variation_name": "Pint", "quantity": "1"}]},
            {"line_items": [{"name": "Vaux Club Pint", "quantity": "1"}]}])
        assert redeem.rung_in_square(date(2027, 1, 9)) == 3


def test_staff_page_needs_its_link_and_shows_code_only_when_on(app):
    c = app.test_client()
    with app.app_context():
        set_setting("staff_key", "k1")
    assert c.get("/tv/staff/nope").status_code == 404
    page = c.get("/tv/staff/k1").get_data(as_text=True)
    assert "today's colour" in page and "Code now" not in page
    with app.app_context():
        set_setting("staff_code_on", "1")
    assert "Code now" in c.get("/tv/staff/k1").get_data(as_text=True)


def test_test_site_password_locks_pages_but_not_webhooks_or_tv(app):
    import base64
    app.config["VS"].SITE_PASSWORD = "letmein"
    try:
        c = app.test_client()
        assert c.get("/").status_code == 401
        assert c.get("/healthz").status_code == 200
        ok = {"Authorization": "Basic " + base64.b64encode(b"vaux:letmein").decode()}
        assert c.get("/", headers=ok).status_code == 200
        anyname = {"Authorization": "Basic " + base64.b64encode(b"michael@vaux.beer:letmein").decode()}
        assert c.get("/", headers=anyname).status_code == 200
        wrong = {"Authorization": "Basic " + base64.b64encode(b"vaux:nope").decode()}
        assert c.get("/", headers=wrong).status_code == 401
        assert c.post("/stripe/webhook", data="{}").status_code != 401
        with app.app_context():
            set_setting("tv_key", "abc")
        assert c.get("/tv/abc").status_code == 200
    finally:
        app.config["VS"].SITE_PASSWORD = ""
