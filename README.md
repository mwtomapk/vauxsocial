# Vaux Social

The Vaux Social website (vauxsocial.co.uk) and the Vaux Club membership:

- **Public site:** home page, the Vaux Club page, joining, membership terms.
- **Member portal (`/me`):** credit balance, member card with QR code, using credits (live voucher with a ticking clock for the bar), booking tasting nights, activity and payments, cancelling.
- **Admin (`/admin`):** edit **rewards** (what credits buy, cost, quantity, dates, on/off), **offers** (shown to members, the public site or both, with dates), **tasting nights** (dates, seats, credit cost, public price, guest list), **club settings** (prices, credits per month, discount, welcome gift, staff code, joining on/off), members (credit adjustments, welcome gift), redemptions and a change log.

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

Runs by itself inside the web app from 6am UK time (once a day, however many workers): releases monthly credits and ends cancelled memberships, and in demo mode takes the pretend payments. To run it by hand: `flask --app vauxsocial daily`. Set `SCHEDULER=false` to switch it off.

## Payments (Stripe)

With `STRIPE_SECRET_KEY` set, joining goes to Stripe's payment page and members manage their card on Stripe's billing page. The app never sees card details. Members are created, credited, paused and ended only from Stripe's webhook events (`/stripe/webhook`):

| Stripe event | What happens |
| --- | --- |
| `checkout.session.completed` | Member created |
| `invoice.paid` | Payment recorded, member active, monthly credit released |
| `invoice.payment_failed` | Member paused (can't use credits) |
| `customer.subscription.updated` | Cancelling at period end, or cancel undone |
| `customer.subscription.deleted` | Membership ended, unused credits removed |
| `charge.dispute.created` | Member paused |

## Emails and WhatsApp

- **Service emails** go to every member automatically: welcome (with their webshop code), monthly credit, booking confirmation, a reminder the day before a tasting night, failed payment, and cancellation.
- **News and offers** are written in Admin → Messages and only go to members who ticked to receive them, with an unsubscribe link. Members can switch them on or off under Account. You can also message everyone booked on a tasting night.
- Every email is stored, so Admin → Messages shows what went to whom. Without `RESEND_API_KEY` nothing is sent (demo mode).
- **WhatsApp:** create a WhatsApp Channel for Vaux Social and paste its link in Admin → Club settings. A "Follow on WhatsApp" button then shows to members and in every email footer.

## Personal webshop codes (Shopify)

Each member gets a code like `CLUB-VC0427` for the member discount at vaux.beer. It's limited to their own Shopify customer (matched by email), turned off when their membership ends or a payment fails, and on again when they're back. Changing the discount % in Settings updates every code. Orders that use a code arrive by webhook and show in the member's activity with the amount saved.

Shopify set-up: in Shopify's Dev Dashboard create an app for the store with the scopes `read_customers, write_customers, read_discounts, write_discounts, read_orders`, install it, and set `SHOPIFY_STORE`, `SHOPIFY_CLIENT_ID` and `SHOPIFY_CLIENT_SECRET` (the same way as the sales tool). Then in Shopify admin → Settings → Notifications → Webhooks, add an "Order creation" webhook (JSON) to `https://vauxsocial.co.uk/shopify/orders` and put its signing secret in `SHOPIFY_WEBHOOK_SECRET`.

## Going live

1. **GitHub:** push this code to a private repo (`vauxsocial`).
2. **Render:** New → Blueprint → pick the repo. It creates the web service with a 1 GB disk for the database. Set `ADMIN_EMAILS` to your email.
3. **Domain:** in Render, open the service → Settings → Custom Domains → add `vauxsocial.co.uk` and `www.vauxsocial.co.uk`. Render shows the DNS records to add at your domain registrar (an A record for the bare domain and a CNAME for www). Certificates are issued automatically.
4. **Stripe (start in test mode):**
   - Products → add "Vaux Club" with two prices: £10 monthly and £100 yearly. Copy each price ID (`price_…`) into `STRIPE_PRICE_MONTHLY` and `STRIPE_PRICE_ANNUAL`.
   - Developers → API keys → copy the secret key into `STRIPE_SECRET_KEY`.
   - Developers → Webhooks → add endpoint `https://vauxsocial.co.uk/stripe/webhook` with the six events above. Copy its signing secret into `STRIPE_WEBHOOK_SECRET`.
   - Settings → Billing → Customer portal: allow updating payment methods, switching between the two prices, viewing invoices and cancelling at the end of the period.
   - Test with card 4242 4242 4242 4242, then swap to live keys and live price IDs.
   - Keep the prices in Admin → Settings the same as the Stripe prices (Stripe is what actually charges).
5. **Email:** add the domain in Resend, set `RESEND_API_KEY`, so login links are emailed.
6. **Before launch:** add a £0 "Vaux Club pint" item in Square on both tills, open the staff page link (Admin → Redemptions) on a device behind the bar, and have the membership terms checked.

## Still to build

- Square: member QR scan at the till for the discount.
- Apple and Google Wallet cards (direct, no third-party service).
- Instagram feed on the home page.

## Pint leaderboard and the TV screen

Admin → Leaderboard. Add each home game (opponent and date). Past games can be typed in by hand.

- **Live count:** on a matchday the site reads completed sales from Square every 30 seconds between the game's start and end times. An item whose name contains "pint" counts as 1, "half" as 0.5. Change the words in Settings if your Square item names differ.
- **Member savings:** the Vaux Club discount applied in Square (the discount's name must contain "Vaux Club"; change it in Settings), plus credit pints handed out from vouchers that day. The average is per member who got the discount today: Square customers, or tabs with the discount where no customer was attached.
- **The TV:** Admin → Leaderboard shows the screen's secret link. Open it in the Fire TV Stick's Silk browser, full screen, and turn off the Fire Stick's screensaver and sleep. It updates every 20 seconds, rotates between the leaderboard, members' savings and a join panel with a QR code, and reloads itself every 6 hours.
- **Welcome messages:** new members are welcomed by first name only if they ticked the box when joining.
- The screen shows venue totals only, never what any one person drank.

Square set-up: create an access token in the Square Developer Dashboard with `ORDERS_READ` and `MERCHANT_PROFILE_READ`, and set `SQUARE_ACCESS_TOKEN` (and `SQUARE_LOCATION_ID` if you have more than one location). Without a token the count is simulated.

## Redeeming at the bar

No PIN and no tokens. A member redeems a reward in the app (credits come off), and at the bar taps **Show to staff now**. The voucher is used at that moment, once, and their phone shows a full-screen live screen for one minute:

- **today's colour**, which changes every day and never repeats two days running;
- a clock ticking in seconds, their first name and the quantity;
- with the **staff code** switched on (Settings), a 4-digit code that changes every 10 minutes.

Staff compare it with the **staff page** (link in Admin → Redemptions; keep it out of customers' sight) and ring the pints up as the £0 "Vaux Club pint" item in Square.

**Daily check:** Admin → Redemptions compares pints redeemed in the app with the £0 item rung in Square, each day. With Square connected, yesterday is checked automatically each morning; without it, type the number in. If more were rung than redeemed, the dashboard warns, and that's the time to switch on the staff code.
