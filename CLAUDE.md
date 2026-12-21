# Notes for working on this repo

- Python 3 / Flask / SQLite, same pattern as the vauxsalestool repo: no ORM, use `q()` and `ex()` in `vauxsocial/db.py`. The schema is in `vauxsocial/schema.sql` and is applied at startup.
- Run the tests with `pytest`. Everything works in demo mode without keys.
- Rules: credits change only through `services/club.py` (`add_credits`), so the ledger always explains the balance. Rewards, offers, tasting nights and club settings are edited in Admin, never hard-coded. Bottomless beer is only ever offered at seated tasting nights with food included, never on matchdays.
