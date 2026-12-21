"""Stripe sends payment events here. Each one is checked against the webhook secret before anything changes."""
import stripe
from flask import Blueprint, current_app, request

from ..services import payments

bp = Blueprint("stripe_hook", __name__)


@bp.route("/stripe/webhook", methods=["POST"])
def webhook():
    cfg = current_app.config["VS"]
    if not cfg.STRIPE_WEBHOOK_SECRET:
        return "Webhooks are not set up", 404
    try:
        event = stripe.Webhook.construct_event(request.get_data(), request.headers.get("Stripe-Signature", ""),
                                               cfg.STRIPE_WEBHOOK_SECRET)
    except (ValueError, stripe.SignatureVerificationError):
        return "Bad signature", 400
    try:
        result = payments.handle_event(event)
    except payments.NotReady:
        return "Not ready, retry", 409
    current_app.logger.info("Stripe %s: %s", event["type"], result)
    return {"ok": True, "result": result}
