"""Settings from the environment. Every integration falls back to demo mode when its keys are missing."""
import os
import secrets

# Defaults for the rules admins can change on the Settings page.
DEFAULT_SETTINGS = {
    "club_name": "Vaux Club",
    "monthly_price_pence": "1000",
    "annual_price_pence": "10000",
    "credits_per_month": "1",
    "discount_pct": "10",
    "welcome_gift": "A Vaux glass and a free pint on your first visit",
    "pints_per_credit_note": "A credit is 2 pints",
    "staff_code_on": "0",
    "free_pint_item": "Vaux Club pint",
    "staff_key": "",
    "booking_cancel_hours": "48",
    "join_open": "1",
    "whatsapp_url": "",
    "tv_key": "",
    "pint_words": "pint",
    "half_words": "half",
    "member_discount_name": "Vaux Club",
    "pint_value_pence": "500",
}


def _list(name):
    return [x.strip().lower() for x in os.environ.get(name, "").split(",") if x.strip()]


class Config:
    def __init__(self, **overrides):
        env = os.environ
        self.SECRET_KEY = env.get("SECRET_KEY") or secrets.token_hex(32)
        self.DATABASE_PATH = env.get("DATABASE_PATH", os.path.join(os.getcwd(), "instance", "vauxsocial.sqlite3"))
        self.BASE_URL = env.get("BASE_URL", "http://127.0.0.1:5000").rstrip("/")
        self.ADMIN_EMAILS = _list("ADMIN_EMAILS")
        self.DEV_LOGIN_AS = (env.get("DEV_LOGIN_AS") or "").strip().lower()
        self.STRIPE_SECRET_KEY = env.get("STRIPE_SECRET_KEY", "")
        self.STRIPE_WEBHOOK_SECRET = env.get("STRIPE_WEBHOOK_SECRET", "")
        self.STRIPE_PRICE_MONTHLY = env.get("STRIPE_PRICE_MONTHLY", "")
        self.STRIPE_PRICE_ANNUAL = env.get("STRIPE_PRICE_ANNUAL", "")
        self.RESEND_API_KEY = env.get("RESEND_API_KEY", "")
        self.MAIL_FROM = env.get("MAIL_FROM", "Vaux Social <club@vauxsocial.co.uk>")
        self.SHOPIFY_STORE = env.get("SHOPIFY_STORE", "").replace("https://", "").replace(".myshopify.com", "").strip("/ ")
        self.SHOPIFY_CLIENT_ID = env.get("SHOPIFY_CLIENT_ID", "")
        self.SHOPIFY_CLIENT_SECRET = env.get("SHOPIFY_CLIENT_SECRET", "")
        self.SHOPIFY_ACCESS_TOKEN = env.get("SHOPIFY_ACCESS_TOKEN", "")
        self.SHOPIFY_WEBHOOK_SECRET = env.get("SHOPIFY_WEBHOOK_SECRET", "")
        self.SQUARE_ACCESS_TOKEN = env.get("SQUARE_ACCESS_TOKEN", "")
        self.SQUARE_LOCATION_ID = env.get("SQUARE_LOCATION_ID", "")
        self.SQUARE_BASE = "https://connect.squareupsandbox.com" if env.get("SQUARE_ENV", "").lower() == "sandbox" else "https://connect.squareup.com"
        # Test site: when set, every page asks for this password first (user name: vaux). Leave empty when live.
        self.SITE_PASSWORD = env.get("SITE_PASSWORD", "")
        self.SCHEDULER = env.get("SCHEDULER", "true").lower() not in ("0", "false", "no")
        for k, v in overrides.items():
            setattr(self, k, v)

    @property
    def demo_payments(self):
        return not self.STRIPE_SECRET_KEY

    @property
    def demo_shopify(self):
        return not (self.SHOPIFY_STORE and (self.SHOPIFY_ACCESS_TOKEN or (self.SHOPIFY_CLIENT_ID and self.SHOPIFY_CLIENT_SECRET)))

    @property
    def demo_square(self):
        return not self.SQUARE_ACCESS_TOKEN

    @property
    def demo_mail(self):
        return not self.RESEND_API_KEY
