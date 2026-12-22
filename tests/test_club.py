from datetime import date

import pytest

from vauxsocial import create_app
from vauxsocial.config import Config
from vauxsocial.db import q, setting


@pytest.fixture
def app(tmp_path):
    cfg = Config(DATABASE_PATH=str(tmp_path / "t.sqlite3"), ADMIN_EMAILS=["boss@vaux.beer"], DEV_LOGIN_AS="",
                 SECRET_KEY="test", STRIPE_SECRET_KEY="", RESEND_API_KEY="", SCHEDULER=False)
    app = create_app(cfg)
    app.config.update(TESTING=True, TESTING_NO_CSRF=True, TODAY_OVERRIDE=date(2027, 1, 10))
    return app


@pytest.fixture
def client(app):
    return app.test_client()


def login(client, email):
    with client.session_transaction() as s:
        s["email"] = email


def join(client, name="Sam Robson", email="sam@example.com", plan="monthly"):
    return client.post("/join", data={"name": name, "email": email, "plan": plan, "agree": "1"})


def bal(app, email="sam@example.com"):
    with app.app_context():
        from vauxsocial.services.club import balance
        return balance(q("SELECT id FROM members WHERE email=?", (email,), one=True)["id"])


def test_join_gives_first_credit_and_logs_in(app, client):
    r = join(client)
    assert r.status_code == 302 and r.headers["Location"].endswith("/me/")
    assert bal(app) == 1
    assert "Hi Sam" in client.get("/me/").get_data(as_text=True)


def test_join_needs_agreement(client):
    r = client.post("/join", data={"name": "A", "email": "a@b.com", "plan": "monthly"}, follow_redirects=True)
    assert "agree" in r.get_data(as_text=True)


def test_redeem_then_show_at_the_bar_uses_it_once(app, client):
    join(client)
    with app.app_context():
        reward = q("SELECT * FROM rewards WHERE title='2 pints'", one=True)
    r = client.post(f"/me/rewards/{reward['id']}/redeem")
    code = r.headers["Location"].rsplit("/", 1)[1]
    assert bal(app) == 0
    # without confirming they're at the bar nothing happens
    client.post(f"/me/voucher/{code}", data={})
    with app.app_context():
        assert q("SELECT status FROM vouchers WHERE code=?", (code,), one=True)["status"] == "open"
    page = client.post(f"/me/voucher/{code}", data={"at_bar": "1"}, follow_redirects=True).get_data(as_text=True)
    assert 'class="live"' in page and "SHOW TO STAFF" in page
    with app.app_context():
        assert q("SELECT status FROM vouchers WHERE code=?", (code,), one=True)["status"] == "used"
    # a second tap can't use it again or bring credits back
    again = client.post(f"/me/voucher/{code}", data={"at_bar": "1"}, follow_redirects=True).get_data(as_text=True)
    assert "already been used" in again
    assert bal(app) == 0


def test_cannot_redeem_without_enough_credits(app, client):
    join(client)
    with app.app_context():
        six = q("SELECT id FROM rewards WHERE title='6 pints'", one=True)["id"]
    r = client.post(f"/me/rewards/{six}/redeem", follow_redirects=True)
    assert "You need 3 credits" in r.get_data(as_text=True)
    assert bal(app) == 1


def test_cancel_open_voucher_refunds(app, client):
    join(client)
    with app.app_context():
        rid = q("SELECT id FROM rewards WHERE title='2 pints'", one=True)["id"]
    code = client.post(f"/me/rewards/{rid}/redeem").headers["Location"].rsplit("/", 1)[1]
    client.post(f"/me/voucher/{code}", data={"action": "cancel"})
    assert bal(app) == 1


def test_monthly_billing_adds_a_credit_each_month(app, client):
    join(client)
    with app.app_context():
        from vauxsocial.services.club import run_daily
        run_daily(date(2027, 2, 10))
        run_daily(date(2027, 3, 10))
        assert q("SELECT COUNT(*) c FROM payments", one=True)["c"] == 3
    assert bal(app) == 3


def test_annual_member_gets_monthly_credits_with_one_payment(app, client):
    join(client, plan="annual")
    with app.app_context():
        from vauxsocial.services.club import run_daily
        for m in (2, 3, 4):
            run_daily(date(2027, m, 10))
        assert q("SELECT COUNT(*) c FROM payments", one=True)["c"] == 1
    assert bal(app) == 4


def test_cancelled_member_loses_credits_when_membership_ends(app, client):
    join(client)
    client.post("/me/account", data={"action": "cancel"})
    with app.app_context():
        from vauxsocial.services.club import run_daily
        run_daily(date(2027, 2, 10))
        assert q("SELECT status FROM members", one=True)["status"] == "lapsed"
    assert bal(app) == 0


def test_booking_costs_credits_and_respects_seats(app, client):
    join(client)
    with app.app_context():
        from vauxsocial.db import ex
        from vauxsocial.services.club import add_credits
        eid = ex("INSERT INTO events(title, starts_at, seats, credit_cost) VALUES ('Winter Stouts','2027-02-10 19:00',1,3)")
        add_credits(1, 5, "test")
    client.post(f"/me/events/{eid}/book")
    assert bal(app) == 3
    r = client.post(f"/me/events/{eid}/book", follow_redirects=True)
    assert "already booked" in r.get_data(as_text=True)


def test_admin_edits_reward_and_members_see_it(app, client):
    login(client, "boss@vaux.beer")
    r = client.post("/admin/rewards/new", data={"title": "Pie and a pint", "description": "Matchday special",
                                                "credit_cost": "2", "quantity": "1", "unit_label": "PIE AND PINT",
                                                "staff_note": "Hand over a pie and a pint", "active": "1", "sort": "5"})
    assert r.status_code == 302
    client.post("/logout")
    join(client)
    assert "Pie and a pint" in client.get("/me/rewards").get_data(as_text=True)


def test_admin_turning_reward_off_hides_it(app, client):
    login(client, "boss@vaux.beer")
    with app.app_context():
        rid = q("SELECT id FROM rewards WHERE title='8 cans'", one=True)["id"]
    client.post(f"/admin/rewards/{rid}", data={"title": "8 cans", "credit_cost": "3", "quantity": "8", "unit_label": "CANS"})
    client.post("/logout")
    join(client)
    assert "8 cans" not in client.get("/me/rewards").get_data(as_text=True)


def test_dated_offer_only_shows_in_its_window(app, client):
    login(client, "boss@vaux.beer")
    client.post("/admin/offers/new", data={"title": "Double credit January", "body": "x", "audience": "members",
                                          "active": "1", "starts_on": "2027-01-01", "ends_on": "2027-01-31"})
    client.post("/admin/offers/new", data={"title": "Summer deal", "body": "y", "audience": "members",
                                          "active": "1", "starts_on": "2027-06-01"})
    client.post("/logout")
    join(client)
    page = client.get("/me/").get_data(as_text=True)
    assert "Double credit January" in page and "Summer deal" not in page


def test_admin_settings_change_price_and_pin(app, client):
    login(client, "boss@vaux.beer")
    from vauxsocial.web.admin import SETTING_FIELDS
    data = {}
    with app.app_context():
        data = {k: setting(k) for k, _l, _t in SETTING_FIELDS}
    data.update(monthly_price_pence="1200", free_pint_item="Club pint", join_open="1")
    client.post("/admin/settings", data=data)
    with app.app_context():
        assert setting("monthly_price_pence") == "1200" and setting("free_pint_item") == "Club pint"


def test_admin_pages_need_admin(client):
    join(client)
    assert client.get("/admin/rewards").status_code == 302


def test_admin_credit_adjustment_is_logged(app, client):
    join(client)
    client.post("/logout")
    login(client, "boss@vaux.beer")
    client.post("/admin/members/1", data={"action": "adjust", "delta": "2", "reason": "Birthday"})
    assert bal(app) == 3
    with app.app_context():
        assert q("SELECT action FROM admin_log", one=True)["action"] == "credits adjusted"


def test_public_pages_render(client):
    for path in ("/", "/club", "/join", "/login", "/terms"):
        assert client.get(path).status_code == 200
