"""Emails to members. Every email is kept in the `emails` table. With no RESEND_API_KEY nothing leaves the site
(demo mode): emails are stored and can be read in Admin → Messages.

Service emails (welcome, credits, bookings, ending) go to every member. News and offers only go to members who
ticked to receive them, and always carry an unsubscribe link.
"""
import secrets

import requests
from flask import current_app

from ..db import ex, q, setting


def _send(to, subject, text):
    cfg = current_app.config["VS"]
    if cfg.demo_mail:
        return "demo"
    try:
        requests.post("https://api.resend.com/emails", headers={"Authorization": f"Bearer {cfg.RESEND_API_KEY}"},
                      json={"from": cfg.MAIL_FROM, "to": [to], "subject": subject, "text": text}, timeout=20).raise_for_status()
        return "sent"
    except requests.RequestException:
        current_app.logger.exception("Email to %s failed", to)
        return "failed"


def send_login_link(email, link):
    status = _send(email, "Your Vaux Club login link",
                   f"Tap this link to log in to the Vaux Club. It works once and expires in 30 minutes.\n\n{link}\n")
    return status == "sent"


def unsub_token(member):
    if member["unsub_token"]:
        return member["unsub_token"]
    tok = secrets.token_urlsafe(16)
    ex("UPDATE members SET unsub_token=? WHERE id=?", (tok, member["id"]))
    return tok


def _footer(member, news):
    cfg = current_app.config["VS"]
    lines = ["", "—", f"{setting('club_name')} · Vaux Social, Monk Street, Sunderland",
             f"Your account: {cfg.BASE_URL}/me/"]
    wa = setting("whatsapp_url")
    if wa:
        lines.append(f"Follow Vaux Social on WhatsApp: {wa}")
    if news:
        lines.append(f"Don't want news and offers? Unsubscribe: {cfg.BASE_URL}/unsubscribe/{unsub_token(member)}")
    return "\n".join(lines)


def to_member(member, kind, subject, body, news=False, message_id=None):
    if news and not member["news_ok"]:
        return "skipped"
    text = f"Hi {member['name'].split(' ')[0]},\n\n{body.strip()}\n{_footer(member, news)}\n"
    status = _send(member["email"], subject, text)
    ex("INSERT INTO emails(member_id, to_email, kind, subject, body, status, message_id) VALUES (?,?,?,?,?,?,?)",
       (member["id"], member["email"], kind, subject, text, status, message_id))
    return status


def member_by_id(mid):
    return q("SELECT * FROM members WHERE id=?", (mid,), one=True)
