"""Shopify sends each new webshop order here, so orders made with a member's code show in their activity."""
from flask import Blueprint, current_app, request

from ..services import shopify

bp = Blueprint("shopify_hook", __name__)


@bp.route("/shopify/orders", methods=["POST"])
def orders():
    body = request.get_data()
    if not shopify.verify(body, request.headers.get("X-Shopify-Hmac-Sha256", "")):
        return "Bad signature", 401
    result = shopify.record_order(request.get_json(force=True, silent=True) or {})
    current_app.logger.info("Shopify order: %s", result)
    return {"ok": True, "result": result}
