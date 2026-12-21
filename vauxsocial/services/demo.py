"""Made-up data so every page has something to show in demo mode."""
from datetime import timedelta

from ..db import ex, q, today
from . import club


def load():
    d = today()
    if not q("SELECT 1 FROM events", one=True):
        for title, days, venue, seats in [("Winter Stouts", 23, "Vaux Social", 40),
                                          ("Seasonal Specials", 51, "Vaux Brewery, Charles Street", 30),
                                          ("Spring Pales", 79, "Vaux Social", 40)]:
            ex("""INSERT INTO events(title, description, starts_at, venue, seats, credit_cost, public_price_pence)
                  VALUES (?,?,?,?,?,?,?)""",
               (title, "Two hours, seated. Food included, bottomless Vaux beer, a tasting flight and the brewer's talk.",
                f"{(d + timedelta(days=days)).isoformat()} 19:00", venue, seats, 3, 3750))
    if not q("SELECT 1 FROM members WHERE email='sam@example.com'", one=True):
        mid = club.join("Sam Robson", "sam@example.com", "monthly")
        club.add_credits(mid, 3, "Adjusted by staff: demo starting balance", by_email="demo")
    return {"events": q("SELECT COUNT(*) c FROM events", one=True)["c"],
            "members": q("SELECT COUNT(*) c FROM members", one=True)["c"]}
