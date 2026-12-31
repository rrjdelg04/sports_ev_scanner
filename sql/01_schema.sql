-- Table: player_game_logs
CREATE TABLE IF NOT EXISTS player_game_logs (
    sport TEXT,
    player_id INTEGER,
    player_name TEXT,
    team TEXT,
    game_date TEXT,
    opponent TEXT,
    is_home INTEGER,
    minutes_or_ip REAL,
    stat_type TEXT,
    stat_value REAL
);

-- Table: market_odds_snapshots
CREATE TABLE IF NOT EXISTS market_odds_snapshots (
    snapshot_time TEXT,
    sport TEXT,
    event_id TEXT,
    player_name TEXT,
    bookmaker TEXT,
    market_type TEXT,
    line REAL,
    side TEXT,
    decimal_odds REAL
);

-- Table: ev_signals
CREATE TABLE IF NOT EXISTS ev_signals (
    run_date TEXT,
    sport TEXT,
    player_name TEXT,
    market_type TEXT,
    target_book TEXT,
    target_line REAL,
    target_odds REAL,
    consensus_fair_prob REAL,
    l5_hit_rate REAL,
    l10_hit_rate REAL,
    ev_percent REAL,
    edge_score REAL
);
