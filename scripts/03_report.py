import os
import sqlite3
import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils.dataframe import dataframe_to_rows
from openpyxl.utils import get_column_letter

# Constants
REPORTS_DIR = "reports"
DB_PATH = "data/sports_ev.db"
REPORT_PATH = os.path.join(REPORTS_DIR, "sports_ev_report.xlsx")


def american_to_implied(odds: float) -> float:
    """Converts American odds to raw implied probability (includes vig)."""
    if odds > 0:
        return 100.0 / (odds + 100.0)
    return abs(odds) / (abs(odds) + 100.0)


def devig_two_way(over_odds: float, under_odds: float) -> tuple[float, float]:
    """Removes sportsbook vig (multiplicative method) to return true fair probabilities."""
    p_over = american_to_implied(over_odds)
    p_under = american_to_implied(under_odds)
    total = p_over + p_under
    return p_over / total, p_under / total


def filter_and_rank_ev_picks(
    df: pd.DataFrame,
    min_books: int = 3,
    min_ev: float = 2.0,   # 2.0% minimum edge (matches ev_percent scale)
    max_ev: float = 14.0,  # 14.0% cap to drop stale/injury-skewed glitches
    max_book_spread: float = 0.06,
) -> pd.DataFrame:
    """Cleans raw EV bot output before exporting to Excel/Midna."""
    clean = df.copy()

    # 1. Require minimum consensus if column exists
    if "num_books" in clean.columns:
        clean = clean[clean["num_books"] >= min_books]

    # 2. Filter out noise (too thin) and stale glitches (suspiciously huge EV)
    if "ev_percent" in clean.columns:
        clean = clean[(clean["ev_percent"] >= min_ev) & (clean["ev_percent"] <= max_ev)]

    # 3. Drop props where sportsbooks wildly disagree if column exists
    if "prob_std" in clean.columns:
        clean = clean[clean["prob_std"] <= max_book_spread]

    # 4. Score picks: balance edge size with win probability
    if {"ev_percent", "consensus_fair_prob"}.issubset(clean.columns):
        book_bonus = (
            np.minimum(clean["num_books"] / 6.0, 1.0)
            if "num_books" in clean.columns
            else 1.0
        )
        clean["quality_score"] = (
            (clean["ev_percent"] / 100.0) * clean["consensus_fair_prob"] * book_bonus
        ).round(4)

        clean["tier"] = np.where(
            (clean["consensus_fair_prob"] >= 0.56) & (clean["ev_percent"] >= 4.0),
            "A",
            np.where(clean["consensus_fair_prob"] >= 0.53, "B", "C"),
        )
        clean = clean.sort_values(by=["tier", "quality_score"], ascending=[True, False])

    return clean.reset_index(drop=True)


def generate_report():
    if not os.path.exists(REPORTS_DIR):
        os.makedirs(REPORTS_DIR)

    conn = sqlite3.connect(DB_PATH)

    try:
        ev_df = pd.read_sql("SELECT * FROM ev_signals ORDER BY run_date DESC", conn)
    except Exception as e:
        print(f"SQL error reading ev_signals: {e}")
        ev_df = pd.DataFrame()

    if ev_df.empty:
        print("No EV signals found, skipping report generation.")
        conn.close()
        return

    try:
        logs_df = pd.read_sql("SELECT * FROM player_game_logs ORDER BY game_date DESC", conn)
    except Exception:
        logs_df = pd.DataFrame()

    # Normalize names
    ev_df["player_name"] = ev_df["player_name"].astype(str).str.strip()
    logs_stats_df = pd.DataFrame()

    if not logs_df.empty:
        logs_df["player_name"] = logs_df["player_name"].astype(str).str.strip()
        logs_stats = []
        for player in logs_df["player_name"].unique():
            p_df = logs_df[logs_df["player_name"] == player].sort_values("game_date")
            p_stats = {"player_name": player}
            for s in ["PTS", "REB", "AST", "FG3M"]:
                if s in p_df.columns:
                    p_stats[f"l5_{s}"] = p_df[s].rolling(window=5, min_periods=1).mean().iloc[-1]
                    p_stats[f"l10_{s}"] = p_df[s].rolling(window=10, min_periods=1).mean().iloc[-1]
            logs_stats.append(p_stats)
        logs_stats_df = pd.DataFrame(logs_stats)

    # 2. Join
    if not logs_stats_df.empty:
        df = ev_df.merge(logs_stats_df, on="player_name", how="left")
    else:
        df = ev_df.copy()

    market_stat_map = {
        "player_points": "PTS",
        "player_rebounds": "REB",
        "player_assists": "AST",
        "player_threes": "FG3M",
    }

    def pick_stat_avg(row, prefix: str):
        stat = market_stat_map.get(row.get("market_type"))
        if stat:
            return row.get(f"{prefix}_{stat}")
        return None

    df["l5_avg"] = df.apply(lambda r: pick_stat_avg(r, "l5"), axis=1)
    df["l10_avg"] = df.apply(lambda r: pick_stat_avg(r, "l10"), axis=1)

    def check_underdog(row):
        ev_val = row.get("ev_percent")
        if ev_val is None or pd.isna(ev_val):
            return "—"
        is_high_ev = ev_val >= 2.0
        l5 = row.get("l5_avg")
        line = row.get("target_line")
        if l5 is not None and pd.notnull(l5) and line is not None and pd.notnull(line):
            if row.get("side") == "Over" and l5 > line:
                return "CHECK"
            if row.get("side") == "Under" and l5 < line:
                return "CHECK"
        return "CHECK" if is_high_ev else "—"

    # Filter outliers & rank by quality BEFORE slicing top 25
    df = filter_and_rank_ev_picks(df).head(25)
    df["underdog_check"] = df.apply(check_underdog, axis=1)

    final_cols = [
        "tier",
        "player_name",
        "market_type",
        "side",
        "target_line",
        "target_odds",
        "consensus_fair_prob",
        "ev_percent",
        "quality_score",
        "l5_avg",
        "l10_avg",
        "underdog_check",
    ]
    existing_cols = [c for c in final_cols if c in df.columns]
    df = df[existing_cols].reset_index(drop=True)

    # 3. Export to Excel
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "EV Report"

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="4F81BD")
    green_fill = PatternFill("solid", fgColor="C6EFCE")
    border = Border(
        left=Side(style="thin", color="D3D3D3"),
        right=Side(style="thin", color="D3D3D3"),
        top=Side(style="thin", color="D3D3D3"),
        bottom=Side(style="thin", color="D3D3D3"),
    )

    if df.empty:
        print("No player EV data to report after filtering.")
    else:
        rows = dataframe_to_rows(df, index=False, header=True)
        for r, row in enumerate(rows, 1):
            for c, value in enumerate(row, 1):
                cell = ws.cell(row=r, column=c, value=value)
                cell.border = border
                if r == 1:
                    cell.font = header_font
                    cell.fill = header_fill
                    cell.alignment = Alignment(horizontal="center")
                else:
                    col_name = df.columns[c - 1]
                    if col_name in ["target_line", "target_odds", "l5_avg", "l10_avg"]:
                        cell.number_format = "0.00"
                        cell.alignment = Alignment(horizontal="center")
                    elif col_name == "ev_percent":
                        cell.value = value / 100.0 if value is not None and not pd.isna(value) else None
                        cell.number_format = "0.00%"
                        cell.alignment = Alignment(horizontal="center")
                    elif col_name == "consensus_fair_prob":
                        cell.number_format = "0.0%"
                        cell.alignment = Alignment(horizontal="center")
                    elif col_name == "quality_score":
                        cell.number_format = "0.0000"
                        cell.alignment = Alignment(horizontal="center")
                    elif col_name in ["side", "underdog_check", "tier"]:
                        cell.alignment = Alignment(horizontal="center")
                    else:
                        cell.alignment = Alignment(horizontal="left")

        for r, row in enumerate(ws.iter_rows(min_row=2), 2):
            if r <= 11:
                for cell in row:
                    cell.fill = green_fill

        for col in ws.columns:
            col_idx = col[0].column
            if col_idx is None:
                continue
            max_length = max((len(str(cell.value)) for cell in col if cell.value is not None), default=0)
            ws.column_dimensions[get_column_letter(col_idx)].width = max(12, max_length + 4)

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions

    # 4. Add Team Picks Tab (Top 5)
    try:
        team_df = pd.read_sql_query("SELECT * FROM team_ev_signals", conn)
        if not team_df.empty:
            team_df = team_df.sort_values("ev_percent", ascending=False).head(5)
            ws_team = wb.create_sheet(title="Team Picks")

            team_cols = [
                "matchup",
                "market_type",
                "pick",
                "target_line",
                "target_odds",
                "consensus_fair_prob",
                "ev_percent",
            ]
            team_cols = [c for c in team_cols if c in team_df.columns]
            team_df = team_df[team_cols]

            rows_team = dataframe_to_rows(team_df, index=False, header=True)
            for r, row in enumerate(rows_team, 1):
                for c, value in enumerate(row, 1):
                    cell = ws_team.cell(row=r, column=c, value=value)
                    cell.border = border
                    if r == 1:
                        cell.font = header_font
                        cell.fill = header_fill
                        cell.alignment = Alignment(horizontal="center")
                    else:
                        cell.fill = green_fill
                        col_name = team_df.columns[c - 1]
                        if col_name in ["target_line", "target_odds"]:
                            cell.number_format = "0.00"
                            cell.alignment = Alignment(horizontal="center")
                        elif col_name == "ev_percent":
                            cell.value = value / 100.0 if value is not None and not pd.isna(value) else None
                            cell.number_format = "0.00%"
                            cell.alignment = Alignment(horizontal="center")
                        elif col_name == "consensus_fair_prob":
                            cell.number_format = "0.0%"
                            cell.alignment = Alignment(horizontal="center")
                        else:
                            cell.alignment = Alignment(horizontal="left")

            for col in ws_team.columns:
                col_idx = col[0].column
                if col_idx is None:
                    continue
                max_length = max((len(str(cell.value)) for cell in col if cell.value is not None), default=0)
                ws_team.column_dimensions[get_column_letter(col_idx)].width = max(12, max_length + 4)

            ws_team.freeze_panes = "A2"
            ws_team.auto_filter.ref = ws_team.dimensions
    except Exception as e:
        print(f"Skipping Team Picks tab: {e}")

    conn.close()
    wb.save(REPORT_PATH)

    print(f"Total picks: {len(df)}")
    if not df.empty and "ev_percent" in df.columns:
        print(f"Positive EV picks: {len(df[df['ev_percent'] > 0])}")
    print(f"Report saved to: {REPORT_PATH}")


if __name__ == "__main__":
    generate_report()