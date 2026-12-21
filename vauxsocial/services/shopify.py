"""Each member's personal webshop code on vaux.beer (Shopify), and the webshop orders that used it.

The code only works for the member's own Shopify customer record, so a shared code is no use to anyone else.
Without Shopify keys (demo mode) the code is still made and shown, but not sent to Shopify.
Sign-in works the same way as the sales tool: a Dev Dashboard app's client ID and secret, or an access token.
Needs the app scopes: read_customers, write_customers, read_discounts, write_discounts, read_orders.
"""
import base64
import hashlib
import hmac
import time
from datetime import datetime, timezone

import requests
from flask import current_app

from ..db import ex, q, setting_int

API_VERSION = "2026-01"
_token = {}


class ShopifyError(Exception):
    pass


def code_for(member):
    return f"CLUB-{member['member_no']}"


def _cfg():
    return current_app.config["VS"]


def _token_for(cfg):
    if cfg.SHOPIFY_ACCESS_TOKEN:
        return cfg.SHOPIFY_ACCESS_TOKEN
    tok, exp = _token.get(cfg.SHOPIFY_STORE, (None, 0))
    if tok and exp > time.time() + 120:
        return tok
    r = requests.post(f"https://{cfg.SHOPIFY_STORE}.myshopify.com/admin/oauth/access_token", timeout=30,
                      data={"grant_type": "client_credentials", "client_id": cfg.SHOPIFY_CLIENT_ID,
                            "client_secret": cfg.SHOPIFY_CLIENT_SECRET})
    if r.status_code >= 400:
        raise ShopifyError(f"Shopify sign-in failed ({r.status_code})")
    j = r.json()
    _token[cfg.SHOPIFY_STORE] = (j["access_token"], time.time() + int(j.get("expires_in") or 86000))
    return j["access_token"]


def gql(query, variables=None):
    cfg = _cfg()
    r = requests.post(f"https://{cfg.SHOPIFY_STORE}.myshopify.com/admin/api/{API_VERSION}/graphql.json", timeout=60,
                      headers={"X-Shopify-Access-Token": _token_for(cfg), "Content-Type": "application/json"},
                      json={"query": query, "variables": variables or {}})
    if r.status_code >= 400:
        raise ShopifyError(f"Shopify {r.status_code}: {r.text[:200]}")
    j = r.json()
    if j.get("errors"):
        raise ShopifyError(f"Shopify: {str(j['errors'])[:300]}")
    return j["data"]


def _user_errors(payload):
    errs = (payload or {}).get("userErrors") or []
    if errs:
        raise ShopifyError("; ".join(e.get("message", "") for e in errs))


def _customer_id(member):
    """Find the member's Shopify customer by email, or create one, so the code can be limited to them."""
    if member["shopify_customer_id"]:
        return member["shopify_customer_id"]
    d = gql("""query($q: String!) { customers(first: 1, query: $q) { nodes { id } } }""", {"q": f"email:{member['email']}"})
    nodes = d["customers"]["nodes"]
    if nodes:
        cid = nodes[0]["id"]
    else:
        first, _, last = member["name"].partition(" ")
        d = gql("""mutation($input: CustomerInput!) { customerCreate(input: $input) { customer { id } userErrors { field message } } }""",
                {"input": {"email": member["email"], "firstName": first, "lastName": last, "tags": ["Vaux Club"]}})
        _user_errors(d["customerCreate"])
        cid = d["customerCreate"]["customer"]["id"]
    ex("UPDATE members SET shopify_customer_id=? WHERE id=?", (cid, member["id"]))
    return cid


def _value():
    return {"percentage": setting_int("discount_pct") / 100}


def ensure_code(member):
    """Give the member their personal code. Safe to call again: it reuses or reactivates the one they have."""
    code = code_for(member)
    ex("UPDATE members SET discount_code=? WHERE id=?", (code, member["id"]))
    if _cfg().demo_shopify:
        return code
    m = q("SELECT * FROM members WHERE id=?", (member["id"],), one=True)
    if m["shopify_discount_id"]:
        set_active(m, True)
        return code
    cid = _customer_id(m)
    d = gql("""mutation($d: DiscountCodeBasicInput!) { discountCodeBasicCreate(basicCodeDiscount: $d) {
                 codeDiscountNode { id } userErrors { field message } } }""",
            {"d": {"title": f"Vaux Club {m['member_no']} ({m['name']})", "code": code,
                   "startsAt": datetime.now(timezone.utc).isoformat(),
                   "context": {"customers": {"add": [cid]}},
                   "customerGets": {"value": _value(), "items": {"all": True}},
                   "appliesOncePerCustomer": False}})
    _user_errors(d["discountCodeBasicCreate"])
    ex("UPDATE members SET shopify_discount_id=? WHERE id=?", (d["discountCodeBasicCreate"]["codeDiscountNode"]["id"], m["id"]))
    return code


def set_active(member, active):
    if _cfg().demo_shopify or not member["shopify_discount_id"]:
        return
    name = "discountCodeActivate" if active else "discountCodeDeactivate"
    d = gql(f"""mutation($id: ID!) {{ {name}(id: $id) {{ userErrors {{ field message }} }} }}""", {"id": member["shopify_discount_id"]})
    _user_errors(d[name])


def update_all_percentages():
    """After the discount % changes in Settings, change every member's code to match."""
    if _cfg().demo_shopify:
        return 0
    n = 0
    for m in q("SELECT * FROM members WHERE shopify_discount_id IS NOT NULL"):
        d = gql("""mutation($id: ID!, $d: DiscountCodeBasicInput!) { discountCodeBasicUpdate(id: $id, basicCodeDiscount: $d) {
                     userErrors { field message } } }""",
                {"id": m["shopify_discount_id"], "d": {"customerGets": {"value": _value(), "items": {"all": True}}}})
        _user_errors(d["discountCodeBasicUpdate"])
        n += 1
    return n


# ---- orders webhook --------------------------------------------------------------------

def verify(body, header):
    secret = _cfg().SHOPIFY_WEBHOOK_SECRET
    if not secret or not header:
        return False
    digest = base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()
    return hmac.compare_digest(digest, header)


def record_order(order):
    """Log a webshop order that used a member code, so it shows in their activity."""
    for dc in order.get("discount_codes") or []:
        code = (dc.get("code") or "").upper()
        m = q("SELECT * FROM members WHERE UPPER(discount_code)=?", (code,), one=True)
        if not m:
            continue
        ref = str(order.get("id"))
        if q("SELECT 1 FROM shop_orders WHERE order_ref=?", (ref,), one=True):
            return "duplicate"
        ex("INSERT INTO shop_orders(member_id, order_ref, order_name, total_pence, saved_pence) VALUES (?,?,?,?,?)",
           (m["id"], ref, order.get("name"), round(float(order.get("total_price") or 0) * 100),
            round(float(dc.get("amount") or 0) * 100)))
        return "recorded"
    return "no member code"
