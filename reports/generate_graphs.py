import sqlite3
import matplotlib.pyplot as plt
from datetime import datetime, timedelta
import matplotlib
from pathlib import Path
matplotlib.use('Agg')

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data/app_usage.db"
OUTPUT_DIR = ROOT / "reports/generated"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

conn = sqlite3.connect(DB)
cursor = conn.cursor()

# ---------- DAILY GRAPH ----------
cursor.execute("""
SELECT app_name, SUM(total_minutes)
FROM usage
WHERE usage_date = date('now')
GROUP BY app_name
ORDER BY SUM(total_minutes) DESC
""")

rows = cursor.fetchall()

if rows:
    apps = [r[0] for r in rows]
    minutes = [r[1] for r in rows]

    plt.figure()
    plt.bar(apps, minutes)
    plt.xticks(rotation=45, ha="right")
    plt.title("Today's Usage (Minutes)")
    plt.tight_layout()
    plt.savefig(OUTPUT_DIR / "daily_usage.png")
    plt.close()

# ---------- WEEKLY TREND ----------
cursor.execute("""
SELECT usage_date, SUM(total_minutes)
FROM usage
WHERE usage_date >= date('now','-6 days')
GROUP BY usage_date
ORDER BY usage_date
""")

rows = cursor.fetchall()

if rows:
    dates = [r[0] for r in rows]
    totals = [r[1] for r in rows]

    plt.figure()
    plt.plot(dates, totals)
    plt.xticks(rotation=45)
    plt.title("Last 7 Days Total Usage (Minutes)")
    plt.tight_layout()
    plt.savefig(OUTPUT_DIR / "weekly_trend.png")
    plt.close()

conn.close()
