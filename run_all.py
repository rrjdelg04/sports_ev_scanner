import subprocess
import sys
import os

def run_step(script_name):
    print(f"--- Running {script_name} ---")
    result = subprocess.run([sys.executable, f"scripts/{script_name}"], capture_output=True, text=True)
    if result.returncode != 0:
        print(f"Error in {script_name}:")
        print(result.stderr)
        sys.exit(1)
    print(result.stdout)
    print(f"--- {script_name} completed ---")

if __name__ == "__main__":
    run_step("01_nba_history.py")
    run_step("02_odds_ev.py")
    run_step("03_report.py")
    print("All steps completed successfully.")
