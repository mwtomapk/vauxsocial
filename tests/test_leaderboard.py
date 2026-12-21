from datetime import date, datetime, timezone

import pytest

from vauxsocial import create_app
from vauxsocial.config import Config

from vauxsocial.db import ex, q, set_setting
from vauxsocial.services import leaderboard as lb


@pytest.fixture
def app(tmp_path):
    cfg = Config(DATABASE_PATH=str(tmp_path / "t.sqlite3"), ADMIN_EMAILS=["boss@vaux.beer"], DEV_LOGIN_AS="",
                 SECRET_KEY="test", STRIPE_SECRET_KEY="", RESEND_API_KEY="", SCHEDULER=False)
    app = create_app(cfg)
    app.config.update(TESTING=True, TESTING_NO_CSRF=True, TODAY_OVERRIDE=date(2027, 1, 10))
    return app


@pytest.fixture
def client(app):
    return app.test_client()


def test_counts_pints_and_halves(app):
    with app.app_context():
        assert lb.pints_in("Wise Men Say Pint", "3") == 3
        assert lb.pints_in("Wise Men Say Half pint", "2") == 1     # halves win over the word pint
        assert lb.pints_in("Crisps", "4") == 0
        set_setting("pint_words", "pint, schooner")
        assert lb.pints_in("Lager Schooner", "2") == 2


def test_tally_orders_counts_member_discount_only(app):
    with app.app_context():
        orders = [{"line_items": [{"name": "Mosaic", "variation_name": "Pint", "quantity": "2"},
                                  {"name": "Mosaic", "variation_name": "Half", "quantity": "1"}],
                   "discounts": [{"name": "Vaux Club 10%", "applied_money": {"amount": 100}}]},
                  {"line_items": [{"name": "Pint of Lager", "quantity": "1"}],
                   "discounts": [{"name": "Staff", "applied_money": {"amount": 250}}]}]
        assert lb.tally_orders(orders) == (3.5, 100, 1)


def test_live_count_from_square(app, monkeypatch):
    with app.app_context():
        app.config["VS"].SQUARE_ACCESS_TOKEN = "x"
        try:
            ex("INSERT INTO fixtures(opponent, match_date, count_from, count_to) VALUES ('Fulham','2026-12-26','10:00','23:00')")
            fx = q("SELECT * FROM fixtures", one=True)
            monkeypatch.setattr(lb, "fetch_orders", lambda s, e: [{"line_items": [{"name": "Pint", "quantity": "40"}]}])
            lb.refresh(fx, datetime(2026, 12, 26, 15, 0, tzinfo=timezone.utc))
            assert q("SELECT pints FROM fixtures", one=True)["pints"] == 40
        finally:
            app.config["VS"].SQUARE_ACCESS_TOKEN = ""


def test_hand_entered_games_are_never_overwritten(app):
    with app.app_context():
        ex("INSERT INTO fixtures(opponent, match_date, pints, manual) VALUES ('Leicester','2026-08-25',267,1)")
        lb.refresh(q("SELECT * FROM fixtures", one=True))
        assert q("SELECT pints FROM fixtures", one=True)["pints"] == 267


def test_board_shows_record_and_only_consenting_first_names(app):
    with app.app_context():
        from vauxsocial.services import club
        ex("INSERT INTO fixtures(opponent, match_date, pints, manual) VALUES ('Sunderland','2026-08-22',2930,1)")
        ex("INSERT INTO fixtures(opponent, match_date, pints, manual) VALUES ('Leicester','2026-08-25',267,1)")
        club.join("Jo Bloggs", "jo@example.com", "monthly", tv=True)
        club.join("Al Private", "al@example.com", "monthly", tv=False)
        b = lb.board()
        assert b["record"]["opponent"] == "Sunderland" and b["record"]["pints"] == 2930
        assert len(b["season"]) == 2
        assert b["members"] == 2
        assert b["welcome"] == ["Jo"]
        # venue totals only: nothing about any one member's drinking
        assert "email" not in str(b) and "Bloggs" not in str(b)


def test_tv_needs_the_secret_link(client, app):
    with app.app_context():
        set_setting("tv_key", "abc123")
    assert client.get("/tv/wrong").status_code == 404
    assert client.get("/tv/abc123").status_code == 200
    r = client.get("/tv/abc123/data")
    assert r.status_code == 200 and "season" in r.get_json()
