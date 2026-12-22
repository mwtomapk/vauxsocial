CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    member_no TEXT UNIQUE,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    plan TEXT NOT NULL DEFAULT 'monthly',          -- monthly | annual
    status TEXT NOT NULL DEFAULT 'active',         -- active | cancelling | lapsed | suspended
    joined_on TEXT NOT NULL,
    next_payment_on TEXT,
    next_credit_on TEXT,
    ends_on TEXT,                                  -- set when cancelling
    welcome_given INTEGER NOT NULL DEFAULT 0,
    stripe_customer_id TEXT,
    stripe_subscription_id TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Every credit earned, spent, refunded or adjusted. The balance is the sum.
CREATE TABLE IF NOT EXISTS credit_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    member_id INTEGER NOT NULL REFERENCES members(id),
    delta INTEGER NOT NULL,
    reason TEXT NOT NULL,
    ref TEXT,
    by_email TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    member_id INTEGER NOT NULL REFERENCES members(id),
    amount_pence INTEGER NOT NULL,
    plan TEXT NOT NULL,
    status TEXT NOT NULL,                          -- paid | failed | refunded
    provider_ref TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- What members can spend credits on. Edited by admins.
CREATE TABLE IF NOT EXISTS rewards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    credit_cost INTEGER NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 1,
    unit_label TEXT NOT NULL DEFAULT 'PINT TOKENS',
    staff_note TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    starts_on TEXT,
    ends_on TEXT,
    sort INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT,
    updated_by TEXT
);

-- Offers and news shown to members (and optionally on the public site). Edited by admins.
CREATE TABLE IF NOT EXISTS offers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    audience TEXT NOT NULL DEFAULT 'members',      -- members | public | both
    active INTEGER NOT NULL DEFAULT 1,
    starts_on TEXT,
    ends_on TEXT,
    sort INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT,
    updated_by TEXT
);

-- Tasting nights and other bookable events.
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    starts_at TEXT NOT NULL,                       -- 'YYYY-MM-DD HH:MM'
    venue TEXT NOT NULL DEFAULT 'Vaux Social',
    seats INTEGER NOT NULL DEFAULT 40,
    credit_cost INTEGER NOT NULL DEFAULT 3,
    public_price_pence INTEGER,
    active INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT,
    updated_by TEXT
);

CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id INTEGER NOT NULL REFERENCES events(id),
    member_id INTEGER NOT NULL REFERENCES members(id),
    status TEXT NOT NULL DEFAULT 'booked',         -- booked | cancelled | attended
    credits INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    cancelled_at TEXT
);

-- A reward being redeemed: shown live on the member's phone until staff mark it used.
CREATE TABLE IF NOT EXISTS vouchers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    member_id INTEGER NOT NULL REFERENCES members(id),
    reward_id INTEGER REFERENCES rewards(id),
    title TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    unit_label TEXT NOT NULL,
    staff_note TEXT NOT NULL DEFAULT '',
    credits INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',           -- open | used | cancelled
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    used_at TEXT
);

CREATE TABLE IF NOT EXISTS login_tokens (
    token TEXT PRIMARY KEY,
    email TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT
);

CREATE TABLE IF NOT EXISTS admin_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    by_email TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- One row per day the daily job has run, so it never runs twice even with several web workers.
CREATE TABLE IF NOT EXISTS job_runs (
    job TEXT NOT NULL,
    day TEXT NOT NULL,
    started_at TEXT NOT NULL DEFAULT (datetime('now')),
    result TEXT,
    PRIMARY KEY (job, day)
);

-- Every email the site sends (or would send, in demo mode).
CREATE TABLE IF NOT EXISTS emails (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    member_id INTEGER REFERENCES members(id),
    to_email TEXT NOT NULL,
    kind TEXT NOT NULL,                            -- welcome | credit | booking | reminder | ending | news | login
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'sent',           -- sent | demo | failed
    message_id INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- News and offers written in Admin → Messages.
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    audience TEXT NOT NULL,
    sent_count INTEGER NOT NULL DEFAULT 0,
    by_email TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Webshop orders that used a member's personal code.
CREATE TABLE IF NOT EXISTS shop_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    member_id INTEGER NOT NULL REFERENCES members(id),
    order_ref TEXT NOT NULL UNIQUE,
    order_name TEXT,
    total_pence INTEGER NOT NULL,
    saved_pence INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Home games for the pint leaderboard. The live figures are refreshed from Square during the counting window.
CREATE TABLE IF NOT EXISTS fixtures (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    opponent TEXT NOT NULL,
    match_date TEXT NOT NULL,                      -- YYYY-MM-DD
    count_from TEXT NOT NULL DEFAULT '10:00',      -- UK time the count starts
    count_to TEXT NOT NULL DEFAULT '23:59',
    pints REAL NOT NULL DEFAULT 0,
    member_saved_pence INTEGER NOT NULL DEFAULT 0,
    member_visits INTEGER NOT NULL DEFAULT 0,       -- members who got the discount (Square customers, else tabs)
    manual INTEGER NOT NULL DEFAULT 0,             -- 1 = pints typed in by hand (past games), never overwritten
    updated_at TEXT
);

-- End-of-day check: free pints rung through Square (as the £0 "Vaux Club pint" item) against pints redeemed in the app.
CREATE TABLE IF NOT EXISTS pint_checks (
    day TEXT PRIMARY KEY,                          -- YYYY-MM-DD (UK)
    rung REAL NOT NULL,
    source TEXT NOT NULL,                          -- square | typed
    checked_at TEXT NOT NULL DEFAULT (datetime('now'))
);
