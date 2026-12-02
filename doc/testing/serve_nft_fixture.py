"""Run ActionPulse against synthetic data for the loopback-only JMeter plan."""

import argparse
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import uvicorn

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path[:0] = [str(BACKEND), str(BACKEND / "tests")]

from app.core import supabase
from main import app
from sqlite_supabase import SQLiteSupabase, _Query

WORKSPACE = "10000000-0000-4000-8000-000000000001"
MEMBER = "10000000-0000-4000-8000-000000000002"
MEETING_COUNT = 20


class BenchmarkQuery(_Query):
    def range(self, start: int, end: int):
        # PostgREST ranges include both endpoints and replace the previous range.
        self.tail = self.tail.split(" LIMIT ", 1)[0]
        self.tail += f" LIMIT {end - start + 1} OFFSET {start}"
        return self


class BenchmarkDatabase(SQLiteSupabase):
    def table(self, name: str) -> BenchmarkQuery:
        return BenchmarkQuery(self, name)


def seed(tasks: int) -> BenchmarkDatabase:
    db = BenchmarkDatabase()
    db.table("profiles").insert({
        "id": MEMBER, "display_name": "Benchmark Member", "email": "benchmark@example.test",
    }).execute()
    db.table("workspaces").insert({
        "id": WORKSPACE, "name": "Benchmark Workspace", "created_by": MEMBER,
    }).execute()
    # Bring this fixture's workspace setting in line with the current migration.
    db.conn.execute(
        "ALTER TABLE workspaces ADD COLUMN employee_performance_visibility TEXT DEFAULT 'organisers'"
    )
    db.table("workspace_members").insert({
        "workspace_id": WORKSPACE, "user_id": MEMBER, "role": "member",
    }).execute()

    first_meeting = datetime(2026, 11, 1, 9, tzinfo=UTC)
    meeting_ids = [str(uuid5(NAMESPACE_URL, f"benchmark/meetings/{i}")) for i in range(MEETING_COUNT)]
    db.table("meetings").insert([
        {
            "id": meeting_id, "workspace_id": WORKSPACE, "organiser_id": MEMBER,
            "title": f"Sprint planning {i + 1:02}", "starts_at": (first_meeting + timedelta(days=i)).isoformat(),
        }
        for i, meeting_id in enumerate(meeting_ids)
    ]).execute()

    task_rows = [
        {
            "id": str(uuid5(NAMESPACE_URL, f"benchmark/tasks/{i}")),
            "workspace_id": WORKSPACE, "meeting_id": meeting_ids[i % MEETING_COUNT],
            "title": f"Synthetic task {i + 1}", "source_excerpt": "Synthetic benchmark fixture.",
            "created_by": MEMBER,
        }
        for i in range(tasks)
    ]
    db.table("tasks").insert(task_rows).execute()
    db.table("task_assignees").insert([
        {"task_id": task["id"], "user_id": MEMBER, "is_primary": True}
        for task in task_rows
    ]).execute()
    return db


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks", type=int, choices=[200, 5000], default=200)
    args = parser.parse_args()
    supabase.db = seed(args.tasks)
    uvicorn.run(app, host="127.0.0.1", port=18765, access_log=False)
