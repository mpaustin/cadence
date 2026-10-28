"""Backfill derived power caches in short transactions, without changing inputs.

From backend: .venv/bin/python scripts/backfill_power.py [--all]
Requires SUPABASE_ACCESS_TOKEN and SUPABASE_URL. Apply the migration first.
"""
import argparse
import os
from urllib.parse import urlparse

import httpx


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all", action="store_true", help="also refresh calculated rows")
    args = parser.parse_args()
    project = "pooufandxpcgiafkvyij"
    if urlparse(os.environ["SUPABASE_URL"]).hostname != f"{project}.supabase.co":
        raise SystemExit("SUPABASE_URL must point to the Cadence project")
    with httpx.Client(
        headers={"Authorization": f"Bearer {os.environ['SUPABASE_ACCESS_TOKEN']}"},
        timeout=120,
    ) as client:
        def query(sql):
            response = client.post(
                f"https://api.supabase.com/v1/projects/{project}/database/query",
                json={"query": sql},
            )
            response.raise_for_status()
            return response.json()

        condition = "" if args.all else "where power_calculation_version is null"
        rows = query(f"select id from public.workouts {condition} order by id")
        for index, row in enumerate(rows, 1):
            # IDs come only from Postgres's UUID column, never from CLI input.
            query(f"select public.refresh_workout_power('{row['id']}'::uuid)")
            print(f"Calculated {index}/{len(rows)}", flush=True)
        coverage = query("""select count(*) as total,
            count(*) filter (where power_calculation_version is null) as pending
            from public.workouts""")[0]
        print(f"Coverage: {coverage['total']} workouts; {coverage['pending']} pending")
        if coverage["pending"]:
            raise SystemExit("Backfill is incomplete")


if __name__ == "__main__":
    main()
