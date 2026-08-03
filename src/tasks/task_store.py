#!/usr/bin/env /usr/bin/python3
"""
Local Task Storage for Personal Knowledge Assistant
SQLite-based storage for extracted tasks
"""

import os
import json
import sqlite3
import datetime
import argparse
import csv

# Configuration — local runtime path (never ~/Documents / OneDrive)
BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DB_PATH = os.path.join(BASE_DIR, "data/tasks.db")
EXTRACTIONS_DIR = os.path.join(BASE_DIR, "data/extractions")


class TaskStore:
    """SQLite-based task storage"""

    def __init__(self):
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
        self.conn = sqlite3.connect(DB_PATH)
        self.conn.row_factory = sqlite3.Row
        self._init_db()

    def _init_db(self):
        """Initialize database schema"""
        cursor = self.conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                meeting_date TEXT,
                who TEXT,
                task TEXT NOT NULL,
                due TEXT,
                context TEXT,
                status TEXT DEFAULT 'pending',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                completed_at TEXT,
                UNIQUE(session_id, task, who)
            )
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status)
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_tasks_who ON tasks(who)
        """)
        self.conn.commit()

    def add_task(self, session_id, who, task, due=None, context=None, meeting_date=None):
        """Add a task to the database"""
        cursor = self.conn.cursor()
        try:
            cursor.execute("""
                INSERT OR IGNORE INTO tasks (session_id, meeting_date, who, task, due, context)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (session_id, meeting_date, who, task, due, context))
            self.conn.commit()
            return cursor.lastrowid
        except sqlite3.Error as e:
            print(f"Error adding task: {e}")
            return None

    def import_from_extraction(self, session_name):
        """Import tasks from an extraction file"""
        extraction_file = os.path.join(EXTRACTIONS_DIR, f"{session_name}.json")

        if not os.path.exists(extraction_file):
            raise FileNotFoundError(f"Extraction not found: {extraction_file}")

        with open(extraction_file, "r") as f:
            extraction = json.load(f)

        tasks_added = 0
        for task in extraction.get("tasks", []):
            result = self.add_task(
                session_id=session_name,
                who=task.get("who", "Unassigned"),
                task=task.get("task", ""),
                due=task.get("due", ""),
                context=task.get("context", ""),
                meeting_date=extraction.get("date")
            )
            if result:
                tasks_added += 1

        return tasks_added

    def import_all_extractions(self):
        """Import tasks from all extractions"""
        if not os.path.isdir(EXTRACTIONS_DIR):
            return 0

        total = 0
        for filename in sorted(os.listdir(EXTRACTIONS_DIR)):
            if filename.endswith(".json"):
                session_name = filename[:-5]
                try:
                    count = self.import_from_extraction(session_name)
                    if count:
                        print(f"Imported {count} tasks from {session_name}")
                        total += count
                except Exception as e:
                    print(f"Error importing {session_name}: {e}")

        return total

    def get_tasks(self, status=None, who=None, limit=50):
        """Get tasks with optional filters"""
        cursor = self.conn.cursor()

        query = "SELECT * FROM tasks WHERE 1=1"
        params = []

        if status:
            query += " AND status = ?"
            params.append(status)

        if who:
            query += " AND who LIKE ?"
            params.append(f"%{who}%")

        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)

        cursor.execute(query, params)
        return [dict(row) for row in cursor.fetchall()]

    def complete_task(self, task_id):
        """Mark a task as completed"""
        cursor = self.conn.cursor()
        cursor.execute("""
            UPDATE tasks
            SET status = 'completed', completed_at = ?
            WHERE id = ?
        """, (datetime.datetime.now().isoformat(), task_id))
        self.conn.commit()
        return cursor.rowcount > 0

    def delete_task(self, task_id):
        """Delete a task"""
        cursor = self.conn.cursor()
        cursor.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        self.conn.commit()
        return cursor.rowcount > 0

    def get_stats(self):
        """Get task statistics"""
        cursor = self.conn.cursor()

        cursor.execute("SELECT COUNT(*) FROM tasks")
        total = cursor.fetchone()[0]

        cursor.execute("SELECT COUNT(*) FROM tasks WHERE status = 'pending'")
        pending = cursor.fetchone()[0]

        cursor.execute("SELECT COUNT(*) FROM tasks WHERE status = 'completed'")
        completed = cursor.fetchone()[0]

        cursor.execute("SELECT who, COUNT(*) as count FROM tasks GROUP BY who ORDER BY count DESC")
        by_person = [dict(row) for row in cursor.fetchall()]

        return {
            "total": total,
            "pending": pending,
            "completed": completed,
            "by_person": by_person
        }

    def export_csv(self, output_path=None):
        """Export tasks to CSV"""
        if output_path is None:
            output_path = os.path.join(BASE_DIR, "data/tasks_export.csv")

        tasks = self.get_tasks(limit=1000)

        with open(output_path, "w", newline="") as f:
            if tasks:
                writer = csv.DictWriter(f, fieldnames=tasks[0].keys())
                writer.writeheader()
                writer.writerows(tasks)

        return output_path

    def export_json(self, output_path=None):
        """Export tasks to JSON"""
        if output_path is None:
            output_path = os.path.join(BASE_DIR, "data/tasks_export.json")

        tasks = self.get_tasks(limit=1000)

        with open(output_path, "w") as f:
            json.dump(tasks, f, indent=2)

        return output_path


def main():
    """CLI interface"""
    parser = argparse.ArgumentParser(description="Task Storage Management")
    parser.add_argument("--import-all", action="store_true", help="Import all extraction tasks")
    parser.add_argument("--import-session", help="Import tasks from specific session")
    parser.add_argument("--list", action="store_true", help="List all pending tasks")
    parser.add_argument("--all", action="store_true", help="Include completed tasks")
    parser.add_argument("--who", help="Filter by person")
    parser.add_argument("--complete", type=int, help="Mark task ID as completed")
    parser.add_argument("--stats", action="store_true", help="Show task statistics")
    parser.add_argument("--export-csv", action="store_true", help="Export to CSV")
    parser.add_argument("--export-json", action="store_true", help="Export to JSON")

    args = parser.parse_args()

    store = TaskStore()

    if args.import_all:
        count = store.import_all_extractions()
        print(f"\nTotal tasks imported: {count}")
        return

    if args.import_session:
        count = store.import_from_extraction(args.import_session)
        print(f"Imported {count} tasks from {args.import_session}")
        return

    if args.list:
        status = None if args.all else "pending"
        tasks = store.get_tasks(status=status, who=args.who)

        if not tasks:
            print("No tasks found")
            return

        print(f"\nTasks ({len(tasks)}):")
        print("-" * 70)
        for t in tasks:
            status_icon = "x" if t["status"] == "completed" else " "
            print(f"[{status_icon}] {t['id']}. {t['who']}: {t['task']}")
            if t["due"] and t["due"] != "No deadline":
                print(f"      Due: {t['due']}")
            if t["context"]:
                print(f"      Context: {t['context'][:60]}...")
        print()
        return

    if args.complete:
        if store.complete_task(args.complete):
            print(f"Task {args.complete} marked as completed")
        else:
            print(f"Task {args.complete} not found")
        return

    if args.stats:
        stats = store.get_stats()
        print(f"\nTask Statistics:")
        print(f"  Total: {stats['total']}")
        print(f"  Pending: {stats['pending']}")
        print(f"  Completed: {stats['completed']}")
        if stats["by_person"]:
            print("\n  By Person:")
            for p in stats["by_person"]:
                print(f"    {p['who']}: {p['count']} tasks")
        return

    if args.export_csv:
        path = store.export_csv()
        print(f"Exported to: {path}")
        return

    if args.export_json:
        path = store.export_json()
        print(f"Exported to: {path}")
        return

    parser.print_help()


if __name__ == "__main__":
    main()
