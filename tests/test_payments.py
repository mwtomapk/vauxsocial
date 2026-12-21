import json
import time
from datetime import date
from unittest import mock

import pytest
import stripe

from vauxsocial import create_app
from vauxsocial.config import Config
from vauxsocial.db import q
from vauxsocial.services import club, payments


@pytest.fixture
def app(tmp_path):
    cfg = Config(DATABASE_PATH=str(tmp_path / "t.sqlite3"), ADMIN_EMAILS=[], DEV_LOGIN_AS="", SECRET_KEY="t",
                 STRIPE_SECRET_KEY="sk_test_x", STRIPE_WEBHOOK_SECRET="whsec_test", STRIPE_PRICE_MONTHLY="price_m",
                 STRIPE_PRICE_ANNUAL="price_a", RESEND_API_KEY="", BASE_URL="https://vauxsocial.co.uk", SCHEDULER=False)
    app = create_app(cfg)
    app.config.update(TESTING=True, TESTING_NO_CSRF=True, TODAY_OVERRIDE=date(2027, 1, 10))
    return app


def ev(kind, obj):
    return {"type": kind, "data": {"object": obj}}


CHECKOUT = {"customer": "cus_1", "subscription": "sub_1", "customer_details": {"email": "Sam@Example.com"},
            "metadata": {"name": "Sam Robson", "plan": "monthly"}}
INVOICE = {"id": "in_1", "customer": "cus_1", "subscription": "sub_1", "created": int(time.time())}


def member(app):
    with app.app_context():
        return q("SELECT * FROM members WHERE email='sam@example.com'", one=True)


def bal(app):
    with app.app_context():
        return club.balance(member(app)["id"])


def test_live_join_sends_to_stripe_checkout(app):
    c = app.test_client()
    with mock.patch("stripe.checkout.Session.create", return_value=mock.Mock(url="https://checkout.stripe.com/x")) as create:
        r = c.post("/join", data={"name": "Sam", "email": "sam@example.com", "plan": "annual", "agree": "1"})
    assert r.status_code == 303 and r.headers["Location"] == "https://checkout.stripe.com/x"
    args = create.call_args.kwargs
    assert args["line_items"][0]["price"] == "price_a" and args["metadata"]["plan"] == "annual"
    with app.app_context():
        assert q("SELECT COUNT(*) c FROM members", one=True)["c"] == 0  # created only when Stripe confirms


def test_checkout_then_paid_invoice_creates_member_with_credit(app):
    with app.app_context():
        assert payments.handle_event(ev("checkout.session.completed", CHECKOUT)) == "created"
        assert payments.handle_event(ev("invoice.paid", INVOICE)) == "paid"
        assert payments.handle_event(ev("invoice.paid", INVOICE)) == "duplicate"
    m = member(app)
    assert m["member_no"] == "VC0001" and m["status"] == "active"
    assert bal(app) == 1


def test_invoice_before_checkout_asks_stripe_to_retry(app):
    with app.app_context():
        with pytest.raises(payments.NotReady):
            payments.handle_event(ev("invoice.paid", INVOICE))


def test_new_api_shape_subscription_under_parent(app):
    inv = {"id": "in_2", "customer": "cus_x", "created": int(time.time()),
           "parent": {"subscription_details": {"subscription": "sub_1"}}}
    with app.app_context():
        payments.handle_event(ev("checkout.session.completed", CHECKOUT))
        assert payments.handle_event(ev("invoice.paid", inv)) == "paid"


def test_failed_payment_suspends_and_next_payment_restores(app):
    with app.app_context():
        payments.handle_event(ev("checkout.session.completed", CHECKOUT))
        payments.handle_event(ev("invoice.paid", INVOICE))
        payments.handle_event(ev("invoice.payment_failed", {**INVOICE, "id": "in_f"}))
        assert member(app)["status"] == "suspended"
        payments.handle_event(ev("invoice.paid", {**INVOICE, "id": "in_3"}))
        assert member(app)["status"] == "active"


def test_suspended_member_cannot_use_credits(app):
    with app.app_context():
        payments.handle_event(ev("checkout.session.completed", CHECKOUT))
        payments.handle_event(ev("invoice.paid", INVOICE))
        payments.handle_event(ev("invoice.payment_failed", {**INVOICE, "id": "in_f"}))
        rid = q("SELECT id FROM rewards WHERE title='2 pints'", one=True)["id"]
        with pytest.raises(club.ClubError):
            club.redeem(member(app), rid)


def test_cancel_at_period_end_then_deleted_ends_membership(app):
    end = int(time.mktime(date(2027, 2, 10).timetuple())) + 43200
    with app.app_context():
        payments.handle_event(ev("checkout.session.completed", CHECKOUT))
        payments.handle_event(ev("invoice.paid", INVOICE))
        sub = {"id": "sub_1", "cancel_at_period_end": True, "items": {"data": [{"current_period_end": end}]}}
        assert payments.handle_event(ev("customer.subscription.updated", sub)) == "cancelling"
        assert member(app)["ends_on"] == "2027-02-10"
        assert payments.handle_event(ev("customer.subscription.updated", {**sub, "cancel_at_period_end": False})) == "undone"
        assert payments.handle_event(ev("customer.subscription.deleted", {"id": "sub_1"})) == "ended"
        assert member(app)["status"] == "lapsed"
    assert bal(app) == 0


def test_dispute_suspends(app):
    with app.app_context():
        payments.handle_event(ev("checkout.session.completed", CHECKOUT))
        assert payments.handle_event(ev("charge.dispute.created", {"customer": "cus_1"})) == "suspended"


def test_live_daily_job_does_not_take_payments(app):
    with app.app_context():
        payments.handle_event(ev("checkout.session.completed", CHECKOUT))
        payments.handle_event(ev("invoice.paid", INVOICE))
        club.run_daily(date(2027, 3, 20), take_payments=False)
        assert q("SELECT COUNT(*) c FROM payments", one=True)["c"] == 1


def test_webhook_rejects_bad_signature_and_accepts_good(app):
    c = app.test_client()
    body = json.dumps(ev("checkout.session.completed", CHECKOUT))
    assert c.post("/stripe/webhook", data=body, headers={"Stripe-Signature": "t=1,v1=bad"}).status_code == 400
    ts = int(time.time())
    sig = stripe.WebhookSignature._compute_signature(f"{ts}.{body}", "whsec_test")
    r = c.post("/stripe/webhook", data=body, headers={"Stripe-Signature": f"t={ts},v1={sig}"})
    assert r.status_code == 200 and r.get_json()["result"] == "created"


def test_member_cancel_calls_stripe(app):
    with app.app_context():
        payments.handle_event(ev("checkout.session.completed", CHECKOUT))
        payments.handle_event(ev("invoice.paid", INVOICE))
    c = app.test_client()
    with c.session_transaction() as s:
        s["email"] = "sam@example.com"
    with mock.patch("stripe.Subscription.modify") as modify:
        c.post("/me/account", data={"action": "cancel"})
    modify.assert_called_once_with("sub_1", cancel_at_period_end=True)
    assert member(app)["status"] == "cancelling"


def test_scheduler_runs_daily_job_once_per_day(app):
    from vauxsocial.db import connect
    from vauxsocial.services import scheduler
    conn = connect(app.config["VS"].DATABASE_PATH)
    assert scheduler.claim(conn, "daily", "2027-01-10") is True
    assert scheduler.claim(conn, "daily", "2027-01-10") is False
    assert scheduler.claim(conn, "daily", "2027-01-11") is True
    conn.close()
