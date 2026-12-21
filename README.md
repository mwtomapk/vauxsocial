# Vaux Social

The Vaux Social website (vauxsocial.co.uk) and the Vaux Club membership:

- **Public site:** home page, the Vaux Club page, joining, membership terms.
- **Member portal (`/me`):** credit balance, member card with QR code, using credits (live voucher with a ticking clock for the bar), booking tasting nights, activity and payments, cancelling.
- **Admin (`/admin`):** edit **rewards** (what credits buy, cost, quantity, dates, on/off), **offers** (shown to members, the public site or both, with dates), **tasting nights** (dates, seats, credit cost, public price, guest list), **club settings** (prices, credits per month, discount, welcome gift, staff PIN, joining on/off), members (credit adjustments, welcome gift), redemptions and a change log.

Credits only come from a cleared payment or an admin adjustment, and every change is a line in `credit_ledger`.

## Try it locally (demo mode, no keys needed)

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
export ADMIN_EMAILS=michael@vaux.beer SECRET_KEY=dev BASE_URL=http://127.0.0.1:5000
flask --app vauxsocial demo-data     # tasting nights and a made-up member (sam@example.com)
flask --app vauxsocial run           # open http://127.0.0.1:5000
```

Log in at `/login`. In demo mode no email is sent: the login link appears on the page. Run the tests with `pytest`.

## Daily job

`flask --app vauxsocial daily` takes due payments (demo), releases monthly credits and ends cancelled memberships. Run it once a day (Render cron job).

## Still to do before going live

1. Stripe: real card payments, the customer billing page (update card, switch plan) and webhooks for failed payments and chargebacks.
2. Square: member QR scan at the till and the member discount.
3. Apple and Google Wallet cards.
4. Resend for login emails (set `RESEND_API_KEY`).
5. Change the staff PIN from 1234 in Settings, and have the terms checked.
