# sports-ev-scanner

A local-first Python and SQLite sports analytics pipeline that ingests historical game logs and odds data, filters and ranks positive expected value (+EV) signals, and exports formatted Excel reports.

## Architecture

- `run_all.py` — End-to-end pipeline runner.
- `sql/01_schema.sql` — SQLite schema definitions (`ev_signals`, `team_ev_signals`, `player_game_logs`).
- `scripts/01_nba_history.py` — Historical NBA game-log ingestion and rolling averages.
- `scripts/02_odds_ev.py` — Odds ingestion, vig removal, and EV signal generation.
- `scripts/03_report.py` — Filtering, tier/quality scoring (`A`/`B`/`C`), Underdog check flags, and styled `.xlsx` export (`reports/sports_ev_report.xlsx`).
- `.env.example` — Environment variable template (local `.env` is ignored).

## Setup

1. Create and activate a virtual environment, then install dependencies (`numpy`, `pandas`, `openpyxl`, `python-dotenv`, plus any API client packages used by your scripts).
2. Copy `.env.example` to `.env` and add your API keys locally:
   ```powershell
   Copy-Item .env.example .env
   
