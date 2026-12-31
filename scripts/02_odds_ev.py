import os
import sqlite3
import pandas as pd
import requests
from dotenv import load_dotenv

from datetime import datetime

# Load environment variables from .env
load_dotenv()
API_KEY = os.getenv("ODDS_API_KEY")

DATA_DIR = 'data'
DB_PATH = os.path.join(DATA_DIR, 'sports_ev.db')

import json

CACHE_PATH = os.path.join(DATA_DIR, 'last_odds_cache.json')
USE_CACHE = True  # Set to True while testing report/EV changes so you burn 0 API credits

def fetch_nba_props():
    if not API_KEY and not USE_CACHE:
        print("Error: ODDS_API_KEY is not set in your .env file.")
        return None

    BASE_URL = "https://api.the-odds-api.com/v4/sports/basketball_nba"
    team_markets = {"h2h", "spreads", "totals"}
    all_markets = "h2h,spreads,totals,player_points,player_rebounds,player_assists,player_threes"

    if USE_CACHE and os.path.exists(CACHE_PATH):
        print("Loading odds from local cache (0 API credits used)...")
        with open(CACHE_PATH, 'r') as f:
            all_cached_games = json.load(f)
        
        # Filter stale games
        from datetime import timezone
        now = datetime.now(timezone.utc)
        cached_games = []
        for g in all_cached_games:
            # Need to get commence_time from the cached data - usually available in odds_data
            commence_time_str = g['odds_data'].get('commence_time')
            if commence_time_str:
                commence_time = datetime.fromisoformat(commence_time_str.replace('Z', '+00:00'))
                if commence_time > now:
                    cached_games.append(g)
        print(f"Loaded {len(cached_games)} valid cached games (filtered out finished/ongoing).")
    else:
        events_url = f"{BASE_URL}/events?apiKey={API_KEY}"
        response = requests.get(events_url, timeout=10)
        if response.status_code != 200:
            print(f"Failed to fetch events: {response.text}")
            return None

        print(f"X-Requests-Remaining: {response.headers.get('x-requests-remaining')}")
        events = response.json()
        from datetime import timezone, timedelta

        cutoff_utc = datetime.now(timezone.utc) + timedelta(minutes=5)
        upcoming_events = [
            e for e in events
            if datetime.fromisoformat(e['commence_time'].replace('Z', '+00:00')) > cutoff_utc
        ]
        target_events = upcoming_events[:8]

        cached_games = []
        for i, event in enumerate(target_events, 1):
            event_id = event['id']
            teams = f"{event['home_team']} vs {event['away_team']}"
            
            # Skip games that have already started
            commence_time = datetime.fromisoformat(event['commence_time'].replace('Z', '+00:00'))
            if commence_time < datetime.now(timezone.utc):
                print(f"Skipping started game {i}: {teams}")
                continue

            print(f"Fetching ALL markets for game {i}/{len(target_events)} ({teams})...")

            odds_url = f"{BASE_URL}/events/{event_id}/odds?apiKey={API_KEY}&regions=us&markets={all_markets}&oddsFormat=decimal"
            odds_resp = requests.get(odds_url, timeout=10)
            
            data = odds_resp.json()
            # Include commence_time in the cached data for future filtering
            data['commence_time'] = event['commence_time']

            remaining = odds_resp.headers.get('x-requests-remaining')
            if remaining:
                print(f"  -> Credits remaining: {remaining}")

            if odds_resp.status_code != 200:
                print(f"  -> Failed ({odds_resp.status_code}): {odds_resp.text}")
                continue

            cached_games.append({
                'event_id': event_id,
                'teams': teams,
                'odds_data': data
            })

        # Save locally so you can re-test with USE_CACHE = True
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(CACHE_PATH, 'w') as f:
            json.dump(cached_games, f)


    team_data = []
    all_props = []

    for game in cached_games:
        event_id = game['event_id']
        teams = game['teams']
        odds_data = game['odds_data']

        for bookmaker in odds_data.get('bookmakers', []):
            for market in bookmaker.get('markets', []):
                market_key = market['key']
                for outcome in market.get('outcomes', []):
                    if market_key in team_markets:
                        team_data.append({
                            'run_date': datetime.now().isoformat(),
                            'sport': 'NBA',
                            'matchup': teams,
                            'market_type': market_key,
                            'pick': outcome['name'],
                            'target_line': outcome.get('point'),
                            'target_odds': outcome['price']
                        })
                    else:
                        all_props.append({
                            'snapshot_time': datetime.now().isoformat(),
                            'sport': 'NBA',
                            'event_id': event_id,
                            'matchup': teams,
                            'player_name': outcome['description'],
                            'bookmaker': bookmaker['title'],
                            'market_type': market_key,
                            'line': outcome.get('point'),
                            'side': outcome['name'],
                            'decimal_odds': outcome['price']
                        })

    # Save top 5 team markets
    conn = sqlite3.connect(DB_PATH)
    if not team_data:
        # Check if table exists before clearing
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='team_ev_signals'")
        if cursor.fetchone():
            conn.execute("DELETE FROM team_ev_signals")
    else:
        team_df = pd.DataFrame(team_data)
        team_df['inv_odds'] = 1 / team_df['target_odds']

        team_summary = team_df.groupby(['matchup', 'market_type', 'pick', 'target_line']).agg({
            'target_odds': 'max',
            'inv_odds': 'mean'
        }).reset_index()

        # Normalize each 2-way market/line pair (abs() pairs -5.5 with +5.5)
        team_summary['abs_line'] = team_summary['target_line'].abs()
        group_cols = ['matchup', 'market_type', 'abs_line']

        # Only keep paired 2-way markets (where both opposing sides are present)
        team_summary['pair_count'] = team_summary.groupby(group_cols)['pick'].transform('count')
        team_summary = team_summary[team_summary['pair_count'] == 2].copy()

        team_summary['consensus_fair_prob'] = (
            team_summary['inv_odds'] /
            team_summary.groupby(group_cols)['inv_odds'].transform('sum')
        )
        
        team_summary['ev_percent'] = (team_summary['target_odds'] * team_summary['consensus_fair_prob'] - 1) * 100
        team_summary['run_date'] = datetime.now().isoformat()
        team_summary['sport'] = 'NBA'

        top_5_team = team_summary.sort_values('ev_percent', ascending=False).head(5)

        top_5_team[['run_date', 'sport', 'matchup', 'market_type', 'pick', 'target_line', 'target_odds', 'consensus_fair_prob', 'ev_percent']].rename(columns={'fair_prob': 'consensus_fair_prob'}).to_sql('team_ev_signals', conn, if_exists='replace', index=False)
        print("Saved top 5 team markets to 'team_ev_signals'.")
    conn.close()

    return pd.DataFrame(all_props)
def calculate_ev(df):
    if df.empty or 'decimal_odds' not in df.columns:
        return pd.DataFrame()
    
    # 0. Filter finished games based on event_id if possible
    # We don't have commence_time in `df` easily here, but we can assume
    # if it passed the filters earlier it's fine. 
    # To be safe, we rely on the `fetch` filters.
    
    # 1. Pivot to get Over/Under side-by-side
    df_pivot = df.pivot_table(
        index=['event_id', 'bookmaker', 'market_type', 'player_name', 'line', 'matchup'],
        columns='side',
        values='decimal_odds'
    ).reset_index()

    # Calculate individual bookmaker no-vig prob for the 'Over'
    # Prob(Over) = Under / (Over + Under)
    # This assumes we have both Over and Under in the pivot
    df_pivot['fair_prob_over'] = df_pivot['Under'] / (df_pivot['Over'] + df_pivot['Under'])
    df_pivot['fair_prob_under'] = 1 - df_pivot['fair_prob_over']

    # 2. Consensus fair probability (simple mean across books if multiple books exist)
    # Note: In real production, we'd group by bookmaker first, but this handles multiple books by aggregation
    consensus = df_pivot.groupby(['event_id', 'market_type', 'player_name', 'line', 'matchup'])[['fair_prob_over', 'fair_prob_under']].mean().reset_index()

    # 3. Calculate EV for both sides
    # Best Over odds
    best_over = df.loc[df['side'] == 'Over'].groupby(['event_id', 'market_type', 'player_name', 'line'])['decimal_odds'].max().reset_index()
    best_over.rename(columns={'decimal_odds': 'best_over_odds'}, inplace=True)
    
    # Best Under odds
    best_under = df.loc[df['side'] == 'Under'].groupby(['event_id', 'market_type', 'player_name', 'line'])['decimal_odds'].max().reset_index()
    best_under.rename(columns={'decimal_odds': 'best_under_odds'}, inplace=True)

    results = consensus.merge(best_over, on=['event_id', 'market_type', 'player_name', 'line'])
    results = results.merge(best_under, on=['event_id', 'market_type', 'player_name', 'line'])

    # 4. EV calculations
    results['ev_percent'] = (results['best_over_odds'] * results['fair_prob_over'] - 1) * 100 # Placeholder for EV
    # Actually need to distinguish Over/Under EV
    results['ev_over'] = (results['best_over_odds'] * results['fair_prob_over'] - 1) * 100
    results['ev_under'] = (results['best_under_odds'] * results['fair_prob_under'] - 1) * 100
    
    # Melt results to long format for saving to ev_signals
    # This keeps schema clean
    long_results = pd.melt(results, 
        id_vars=['event_id', 'market_type', 'player_name', 'line', 'matchup', 'fair_prob_over', 'fair_prob_under', 'best_over_odds', 'best_under_odds'],
        value_vars=['ev_over', 'ev_under'],
        var_name='side', value_name='ev_percent')
    
    long_results['side'] = long_results['side'].str.replace('ev_', '').str.capitalize()
    
    # Map fair_prob based on side
    long_results['consensus_fair_prob'] = long_results.apply(lambda x: x['fair_prob_over'] if x['side'] == 'Over' else x['fair_prob_under'], axis=1)
    long_results['target_odds'] = long_results.apply(lambda x: x['best_over_odds'] if x['side'] == 'Over' else x['best_under_odds'], axis=1)

    return long_results

def main():
    props = fetch_nba_props()
    if props is not None and not props.empty:
        ev_results = calculate_ev(props)
        
        # Format the print
        pd.set_option('display.max_columns', None)
        pd.set_option('display.width', 140)
        
        if not ev_results.empty and 'ev_percent' in ev_results.columns:
            print("\nTop 15 EV+ Picks:")
            # Selecting relevant columns for display
            display_cols = ['player_name', 'matchup', 'market_type', 'line', 'side', 'target_odds', 'consensus_fair_prob', 'ev_percent']
            print(ev_results.sort_values('ev_percent', ascending=False).head(15)[display_cols].to_string(index=False))
            
            # Save to SQLite (Overwriting table to ensure no stale data)
            conn = sqlite3.connect(DB_PATH)
            ev_results = ev_results.rename(columns={
                'player_name': 'player_name',
                'matchup': 'matchup',
                'market_type': 'market_type',
                'line': 'target_line',
                'target_odds': 'target_odds',
                'consensus_fair_prob': 'consensus_fair_prob',
                'ev_percent': 'ev_percent',
                'side': 'side'
            })
            ev_results['run_date'] = datetime.now().isoformat()
            ev_results['sport'] = 'NBA'
            
            cols = ['run_date', 'sport', 'player_name', 'matchup', 'market_type', 'target_line', 'target_odds', 'consensus_fair_prob', 'ev_percent', 'side']
            top_25 = ev_results.sort_values('ev_percent', ascending=False).head(25)
            # `if_exists='replace'` clears the table of old rows
            top_25[cols].to_sql('ev_signals', conn, if_exists='replace', index=False)
            conn.close()
            print("Successfully updated 'ev_signals' table.")
        else:
            # Clear existing table if no results
            conn = sqlite3.connect(DB_PATH)
            cursor = conn.cursor()
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='ev_signals'")
            if cursor.fetchone():
                conn.execute("DELETE FROM ev_signals")
            conn.close()
            print("No player props with EV available for upcoming games right now.")
    else:
        # Clear existing tables if no props
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='ev_signals'")
        if cursor.fetchone():
            conn.execute("DELETE FROM ev_signals")
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='team_ev_signals'")
        if cursor.fetchone():
            conn.execute("DELETE FROM team_ev_signals")
        conn.close()
        print("No player props available.")

if __name__ == "__main__":
    main()
