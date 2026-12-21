"""Stripe: checkout for new members, the billing page, cancelling, and the webhook events that drive the club.

Stripe is the record of who has paid. The app only releases credits after Stripe says a payment went through
(invoice.paid). Everything here is skipped in demo mode (no STRIPE_SECRET_KEY).
"""
from datetime import date, datetime, timezone

import stripe
from flask import current_app, url_for

from ..db import ex, q
from . import club


def _key():
    cfg = current_app.config["VS"]
    stripe.api_key = cfg.STRIPE_SECRET_KEY
    return cfg


def _plain(obj):
    """Stripe's library returns objects that aren't dicts in newer versions; work with plain dicts."""
    return obj.to_dict() if hasattr(obj, "to_dict") else obj


def _day(ts):
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).date()


def start_checkout(name, email, plan, news=False, tv=False):
    """Send a new member to Stripe's payment page. The member is created when Stripe confirms."""
    cfg = _key()
    name, email = (name or "").strip(), (email or "").strip().lower()
    if not name or "@" not in email:
        raise club.ClubError("Please give your name and a valid email address.")
    if q("SELECT 1 FROM members WHERE email=?", (email,), one=True):
        raise club.ClubError("That email address is already a member. Log in instead.")
    price = cfg.STRIPE_PRICE_ANNUAL if plan == "annual" else cfg.STRIPE_PRICE_MONTHLY
    if not price:
        raise club.ClubError("Payments aren't set up yet. Please try again soon.")
    session = stripe.checkout.Session.create(
        mode="subscription",
        line_items=[{"price": price, "quantity": 1}],
        customer_email=email,
        metadata={"name": name, "plan": plan, "news": "1" if news else "0", "tv": "1" if tv else "0"},
        subscription_data={"metadata": {"name": name, "plan": plan}},
        success_url=cfg.BASE_URL + url_for("public.join_done") + "?session_id={CHECKOUT_SESSION_ID}",
        cancel_url=cfg.BASE_URL + url_for("public.join", plan=plan),
    )
    return session.url


def finished_checkout_email(session_id):
    """After Stripe sends the member back, confirm the payment really completed and return their email."""
    _key()
    s = _plain(stripe.checkout.Session.retrieve(session_id))
    if s.get("status") != "complete":
        return None
    return (s.get("customer_details") or {}).get("email", "").lower() or None


def billing_page_url(member):
    cfg = _key()
    portal = stripe.billing_portal.Session.create(customer=member["stripe_customer_id"],
                                                  return_url=cfg.BASE_URL + url_for("member.account"))
    return portal.url


def set_cancel(member, cancel):
    """Cancel at the end of the paid period, or undo that. Stripe's webhook then updates the member."""
    _key()
    stripe.Subscription.modify(member["stripe_subscription_id"], cancel_at_period_end=bool(cancel))


# ---- webhook events -----------------------------------------------------------------

class NotReady(Exception):
    """The event arrived before the one it depends on. Stripe retries, so ask it to."""


def _sub_id(inv):
    """Newer Stripe API versions moved the subscription id under parent.subscription_details."""
    if inv.get("subscription"):
        return inv["subscription"]
    parent = inv.get("parent") or {}
    return (parent.get("subscription_details") or {}).get("subscription")


def _period_end(sub):
    if sub.get("current_period_end"):
        return sub["current_period_end"]
    items = ((sub.get("items") or {}).get("data") or [])
    if items and items[0].get("current_period_end"):
        return items[0]["current_period_end"]
    return sub.get("cancel_at") or datetime.now().timestamp()


def _member_by(field, value):
    return q(f"SELECT * FROM members WHERE {field}=?", (value,), one=True) if value else None


def handle_event(event):
    event = _plain(event)
    kind = event["type"]
    obj = event["data"]["object"]
    handler = HANDLERS.get(kind)
    return handler(obj) if handler else "ignored"


def _checkout_completed(s):
    email = ((s.get("customer_details") or {}).get("email") or s.get("customer_email") or "").lower()
    meta = s.get("metadata") or {}
    if _member_by("email", email):
        ex("UPDATE members SET stripe_customer_id=?, stripe_subscription_id=? WHERE email=?",
           (s.get("customer"), s.get("subscription"), email))
        return "linked"
    plan = meta.get("plan") if meta.get("plan") in ("monthly", "annual") else "monthly"
    mid = ex("""INSERT INTO members(name, email, plan, joined_on, stripe_customer_id, stripe_subscription_id, news_ok, tv_ok)
                VALUES (?,?,?,?,?,?,?,?)""",
             (meta.get("name") or email.split("@")[0], email, plan, date.today().isoformat(),
              s.get("customer"), s.get("subscription"), 1 if meta.get("news") == "1" else 0, 1 if meta.get("tv") == "1" else 0))
    ex("UPDATE members SET member_no=? WHERE id=?", (f"VC{mid:04d}", mid))
    club.after_join(mid)
    return "created"


def _invoice_paid(inv):
    m = _member_by("stripe_subscription_id", _sub_id(inv)) or _member_by("stripe_customer_id", inv.get("customer"))
    if not m:
        raise NotReady("member not created yet")
    if q("SELECT 1 FROM payments WHERE provider_ref=?", (inv["id"],), one=True):
        return "duplicate"
    club.take_payment(m["id"], _day(inv.get("created") or datetime.now().timestamp()), ok=True, provider_ref=inv["id"])
    return "paid"


def _invoice_failed(inv):
    m = _member_by("stripe_subscription_id", _sub_id(inv)) or _member_by("stripe_customer_id", inv.get("customer"))
    if not m:
        return "unknown member"
    if q("SELECT 1 FROM payments WHERE provider_ref=? AND status='failed'", (inv["id"],), one=True):
        return "duplicate"
    club.take_payment(m["id"], _day(inv.get("created") or datetime.now().timestamp()), ok=False, provider_ref=inv["id"])
    return "suspended"


def _subscription_updated(sub):
    m = _member_by("stripe_subscription_id", sub.get("id"))
    if not m:
        return "unknown member"
    if sub.get("cancel_at_period_end") and m["status"] in ("active", "suspended"):
        ends = _day(_period_end(sub)).isoformat()
        ex("UPDATE members SET status='cancelling', ends_on=? WHERE id=?", (ends, m["id"]))
        return "cancelling"
    if not sub.get("cancel_at_period_end") and m["status"] == "cancelling":
        club.undo_cancel(m["id"])
        return "undone"
    return "no change"


def _subscription_deleted(sub):
    m = _member_by("stripe_subscription_id", sub.get("id"))
    if not m:
        return "unknown member"
    ex("UPDATE members SET ends_on=? WHERE id=?", (date.today().isoformat(), m["id"]))
    club.end_membership(m["id"])
    return "ended"


def _dispute(dispute):
    m = _member_by("stripe_customer_id", dispute.get("customer"))
    if not m and dispute.get("charge"):
        _key()
        charge = _plain(stripe.Charge.retrieve(dispute["charge"]))
        m = _member_by("stripe_customer_id", charge.get("customer"))
    if not m:
        return "unknown member"
    ex("UPDATE members SET status='suspended' WHERE id=?", (m["id"],))
    club.code_active(m["id"], False)
    return "suspended"


HANDLERS = {
    "checkout.session.completed": _checkout_completed,
    "invoice.paid": _invoice_paid,
    "invoice.payment_failed": _invoice_failed,
    "customer.subscription.updated": _subscription_updated,
    "customer.subscription.deleted": _subscription_deleted,
    "charge.dispute.created": _dispute,
}
