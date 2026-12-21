"""Login emails. With no RESEND_API_KEY the link is shown on screen instead (demo mode)."""
import requests
from flask import current_app


def send_login_link(email, link):
    cfg = current_app.config["VS"]
    if cfg.demo_mail:
        current_app.logger.info("Demo login link for %s: %s", email, link)
        return False
    requests.post(
        "https://api.resend.com/emails",
        headers={"Authorization": f"Bearer {cfg.RESEND_API_KEY}"},
        json={
            "from": cfg.MAIL_FROM,
            "to": [email],
            "subject": "Your Vaux Club login link",
            "text": f"Tap this link to log in to the Vaux Club. It works once and expires in 30 minutes.\n\n{link}\n",
        },
        timeout=20,
    ).raise_for_status()
    return True
