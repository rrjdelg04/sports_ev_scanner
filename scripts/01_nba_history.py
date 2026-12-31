import sqlite3
import pandas as pd
import os
import time
import difflib
from nba_api.stats.endpoints import playergamelog
from nba_api.stats.static import players as nba_players
from datetime import datetime

# Setup paths
DATA_DIR = 'data'
DB_PATH = os.path.join(DATA_DIR, 'sports_ev.db')
SCHEMA_PATH = 'sql/01_schema.sql'

def initialize_db():
    if not os.path.exists(DATA_DIR):
        os.makedirs(DATA_DIR)
    
    conn = sqlite3.connect(DB_PATH)
    # Check if table exists before creating
    cursor = conn.cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='player_game_logs'")
    if not cursor.fetchone():
        with open(SCHEMA_PATH, 'r') as f:
            schema = f.read()
        conn.executescript(schema)
        conn.commit()
    conn.close()
    print(f"Database initialized at {DB_PATH}")

def fetch_dynamic_nba_data():
    conn = sqlite3.connect(DB_PATH)
    # Get all distinct players from ev_signals
    player_names = pd.read_sql("SELECT DISTINCT player_name FROM ev_signals", conn)['player_name'].tolist()
    conn.close()
    
    # Get all active players from nba_api
    all_nba_players = nba_players.get_players()
    all_names_list = [p['full_name'] for p in all_nba_players]
    
    all_logs = []
    
    for name in player_names:
        try:
            # 1. Exact case-insensitive match
            player_info = next((p for p in all_nba_players if p['full_name'].lower() == name.lower()), None)
            
            # 2. Fallback to fuzzy match
            if not player_info:
                matches = difflib.get_close_matches(name, all_names_list, n=1, cutoff=0.8)
                if matches:
                    best_match = matches[0]
                    player_info = next((p for p in all_nba_players if p['full_name'] == best_match), None)
                    print(f"Matched {name} to {best_match} via fuzzy match.")

            if not player_info:
                print(f"[SKIP] Could not match player: {name}")
                continue
                
            print(f"Fetching logs for {player_info['full_name']}...")
            gamelog = playergamelog.PlayerGameLog(player_id=player_info['id'], season='2024')
            df = gamelog.get_data_frames()[0]
            
            # Simple processing
            df['player_name'] = player_info['full_name']
            df['player_id'] = player_info['id']
            df['sport'] = 'NBA'
            df['game_date'] = df['GAME_DATE']
            df['minutes_or_ip'] = df['MIN']
            
            # Keep necessary columns
            all_logs.append(df[['sport', 'player_id', 'player_name', 'game_date', 'minutes_or_ip', 'PTS', 'REB', 'AST', 'FG3M']])
            
            time.sleep(0.6)
            
        except Exception as e:
            print(f"Error fetching {name}: {e}")
            continue
            
    if not all_logs:
        return pd.DataFrame()
        
    return pd.concat(all_logs)

def main():
    initialize_db()
    data = fetch_dynamic_nba_data()
    
    if not data.empty:
        # Save to DB
        conn = sqlite3.connect(DB_PATH)
        data.to_sql('player_game_logs', conn, if_exists='replace', index=False)
        conn.close()
        print(f"Saved {len(data)} game logs to database.")
    else:
        print("No game log data fetched.")

if __name__ == "__main__":
    main()
