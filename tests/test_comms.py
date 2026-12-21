import base64
import hashlib
import hmac
import json
from datetime import date
from unittest import mock

import pytest

from vauxsocial import create_app
from vauxsocial.config import Config
from vauxsocial.db import ex, q


def make_app(tmp_path, **over):
    base = dict(DATABASE_PATH=str(tmp_path / "t.sqlite3"), ADMIN_EMAILS=["boss@vaux.beer"], DEV_LOGIN_AS="",
                SECRET_KEY="t", STRIPE_SECRET_KEY="", RESEND_API_KEY="", SCHEDULER=False,
                SHOPIFY_WEBHOOK_SECRET="shpss_test", BASE_URL="https://vauxsocial.co.uk")
    base.update(over)
    app = create_app(Config(**base))
    app.config.update(TESTING=True, TESTING_NO_CSRF=True, TODAY_OVERRIDE=date(2027, 1, 10))
    return app


@pytest.fixture
def app(tmp_path):
    return make_app(tmp_path)


def join(c, email="sam@example.com", news=True, name="Sam Robson"):
    data = {"name": name, "email": email, "plan": "monthly", "agree": "1"}
    if news:
        data["news"] = "1"
    return c.post("/join", data=data)


def emails(app, kind=None):
    with app.app_context():
        return q("SELECT * FROM emails" + (" WHERE kind=?" if kind else ""), (kind,) if kind else ())


def test_join_gives_personal_code_and_welcome_email(app):
    c = app.test_client()
    join(c)
    with app.app_context():
        m = q("SELECT * FROM members", one=True)
    assert m["discount_code"] == "CLUB-VC0001" and m["news_ok"] == 1
    w = emails(app, "welcome")
    assert len(w) == 1 and "CLUB-VC0001" in w[0]["body"] and w[0]["status"] == "demo"
    assert "CLUB-VC0001" in c.get("/me/").get_data(as_text=True)


def test_news_goes_only_to_members_who_opted_in(app):
    c = app.test_client()
    join(c, "a@example.com", news=True, name="Ann A")
    c.post("/logout")
    join(c, "b@example.com", news=False, name="Ben B")
    c.post("/logout")
    with c.session_transaction() as s:
        s["email"] = "boss@vaux.beer"
    c.post("/admin/messages", data={"audience": "all", "subject": "Derby day", "body": "Doors at 11.", "confirm": "yes"})
    news = emails(app, "news")
    assert [e["to_email"] for e in news] == ["a@example.com"]
    assert "/unsubscribe/" in news[0]["body"]


def test_message_needs_confirmation(app):
    c = app.test_client()
    join(c)
    c.post("/logout")
    with c.session_transaction() as s:
        s["email"] = "boss@vaux.beer"
    c.post("/admin/messages", data={"audience": "all", "subject": "x", "body": "y"})
    assert emails(app, "news") == []


def test_unsubscribe_link_turns_news_off(app):
    c = app.test_client()
    join(c)
    with app.app_context():
        from vauxsocial.services.mail import unsub_token
        tok = unsub_token(q("SELECT * FROM members", one=True))
    c.post(f"/unsubscribe/{tok}")
    with app.app_context():
        assert q("SELECT news_ok FROM members", one=True)["news_ok"] == 0


def test_member_can_switch_news_in_account(app):
    c = app.test_client()
    join(c, news=False)
    c.post("/me/account", data={"action": "news", "news_ok": "1"})
    with app.app_context():
        assert q("SELECT news_ok FROM members", one=True)["news_ok"] == 1


def test_booking_confirmation_and_reminder_emails(app):
    c = app.test_client()
    join(c)
    with app.app_context():
        from vauxsocial.services import club
        eid = ex("INSERT INTO events(title, starts_at, seats, credit_cost) VALUES ('Winter Stouts','2027-01-11 19:00',40,1)")
    c.post(f"/me/events/{eid}/book")
    assert len(emails(app, "booking")) == 1
    with app.app_context():
        assert club.send_reminders(date(2027, 1, 10)) == 1
        assert club.send_reminders(date(2027, 1, 10)) == 0
    assert len(emails(app, "reminder")) == 1


def sign(body):
    return base64.b64encode(hmac.new(b"shpss_test", body, hashlib.sha256).digest()).decode()


def test_webshop_order_with_member_code_shows_in_activity(app):
    c = app.test_client()
    join(c)
    order = {"id": 9001, "name": "#1042", "total_price": "32.40",
             "discount_codes": [{"code": "club-vc0001", "amount": "3.60"}]}
    body = json.dumps(order).encode()
    assert c.post("/shopify/orders", data=body, headers={"X-Shopify-Hmac-Sha256": "bad"}).status_code == 401
    r = c.post("/shopify/orders", data=body, headers={"X-Shopify-Hmac-Sha256": sign(body)})
    assert r.get_json()["result"] == "recorded"
    r = c.post("/shopify/orders", data=body, headers={"X-Shopify-Hmac-Sha256": sign(body)})
    assert r.get_json()["result"] == "duplicate"
    page = c.get("/me/activity").get_data(as_text=True)
    assert "#1042" in page and "saved £3.60" in page


def test_order_without_member_code_is_ignored(app):
    c = app.test_client()
    body = json.dumps({"id": 1, "total_price": "10", "discount_codes": [{"code": "XMAS10", "amount": "1"}]}).encode()
    assert c.post("/shopify/orders", data=body, headers={"X-Shopify-Hmac-Sha256": sign(body)}).get_json()["result"] == "no member code"


def test_live_shopify_code_is_limited_to_the_member(tmp_path):
    app = make_app(tmp_path, SHOPIFY_STORE="vaux-beer", SHOPIFY_ACCESS_TOKEN="shpat_x")
    calls = []

    def fake_gql(query, variables=None):
        calls.append((query, variables))
        if "customers(first" in query:
            return {"customers": {"nodes": [{"id": "gid://shopify/Customer/77"}]}}
        if "discountCodeBasicCreate" in query:
            return {"discountCodeBasicCreate": {"codeDiscountNode": {"id": "gid://shopify/DiscountCodeNode/5"}, "userErrors": []}}
        if "discountCodeDeactivate" in query:
            return {"discountCodeDeactivate": {"userErrors": []}}
        raise AssertionError(query)

    with mock.patch("vauxsocial.services.shopify.gql", side_effect=fake_gql):
        c = app.test_client()
        join(c)
        create = next(v for qy, v in calls if "discountCodeBasicCreate" in qy)["d"]
        assert create["code"] == "CLUB-VC0001"
        assert create["context"] == {"customers": {"add": ["gid://shopify/Customer/77"]}}
        assert create["customerGets"]["value"] == {"percentage": 0.1}
        c.post("/me/account", data={"action": "cancel"})
        with app.app_context():
            from vauxsocial.services import club
            club.run_daily(date(2027, 2, 10))
        assert any("discountCodeDeactivate" in qy for qy, _ in calls)


def test_whatsapp_link_setting_shows_on_member_home(app):
    c = app.test_client()
    with c.session_transaction() as s:
        s["email"] = "boss@vaux.beer"
    from vauxsocial.web.admin import SETTING_FIELDS
    with app.app_context():
        from vauxsocial.db import setting
        data = {k: setting(k) for k, _l, _t in SETTING_FIELDS}
    data.update(whatsapp_url="https://whatsapp.com/channel/abc", join_open="1")
    c.post("/admin/settings", data=data)
    c.post("/logout")
    join(c)
    assert "https://whatsapp.com/channel/abc" in c.get("/me/").get_data(as_text=True)
