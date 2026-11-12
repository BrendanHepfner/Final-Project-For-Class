"""Run all due saved searches once and exit. For Windows Task Scheduler / cron:
    python -m app.run_alerts
"""
import asyncio

from . import alerts, db


def main():
    db.init()
    n = asyncio.run(alerts.run_due())
    print(f"JobFinder: {n} new posting(s) found.")


if __name__ == "__main__":
    main()
