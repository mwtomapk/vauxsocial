"""Built-in scheduler, like the sales tool's: runs the daily job by itself, so no cron set-up is needed.

Each web worker starts a small thread that checks every few minutes. The first worker to claim today's row in
job_runs runs the job; the others see the row and skip it. Runs from 6am UK time, or on start-up if missed.
"""
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from ..db import connect

UK = ZoneInfo("Europe/London")
RUN_FROM_HOUR = 6


def claim(conn, job, day):
    cur = conn.execute("INSERT OR IGNORE INTO job_runs(job, day) VALUES (?, ?)", (job, day))
    conn.commit()
    return cur.rowcount == 1


def tick(app):
    now = datetime.now(UK)
    if now.hour < RUN_FROM_HOUR:
        return None
    cfg = app.config["VS"]
    conn = connect(cfg.DATABASE_PATH)
    try:
        if not claim(conn, "daily", now.date().isoformat()):
            return None
    finally:
        conn.close()
    with app.app_context():
        from . import club
        from ..db import ex
        result = club.run_daily(take_payments=cfg.demo_payments)
        try:
            from . import redeem
            redeem.nightly()
        except Exception:  # a Square hiccup must not stop the daily job; the check can be run from Admin
            app.logger.exception("Pint check failed")
        ex("UPDATE job_runs SET result=? WHERE job='daily' AND day=?", (str(result), now.date().isoformat()))
        app.logger.info("Daily job: %s", result)
        return result


def live_tick(app):
    """Recount today's matchday pints from Square. Several workers may do this at once; each just writes the same total."""
    with app.app_context():
        from . import leaderboard
        return leaderboard.tick()


def start(app, every_seconds=300, live_seconds=30):
    def loop():
        last_daily = 0
        while True:
            if time.time() - last_daily >= every_seconds:
                last_daily = time.time()
                try:
                    tick(app)
                except Exception:  # keep the thread alive; the next tick tries again tomorrow
                    app.logger.exception("Daily job failed")
            try:
                live_tick(app)
            except Exception:
                app.logger.exception("Leaderboard count failed")
            time.sleep(live_seconds)
    threading.Thread(target=loop, daemon=True, name="vauxsocial-scheduler").start()
