#!/usr/bin/env python3
"""
TasksDB - Wrapper for TaskStore to provide API-compatible interface

This module adapts the existing TaskStore (used for meeting extraction tasks)
to the interface expected by the web API endpoints.
"""

import os
import sys
import sqlite3
from datetime import datetime
from typing import List, Dict, Optional

# Add parent to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tasks.task_store import TaskStore, DB_PATH


class TasksDB:
    """
    API-compatible wrapper around TaskStore.

    Provides methods expected by main.py API endpoints while using
    the underlying TaskStore SQLite database.
    """

    def __init__(self):
        self.store = TaskStore()
        self._ensure_api_columns()

    def _ensure_api_columns(self):
        """Add API-specific columns if they don't exist"""
        cursor = self.store.conn.cursor()

        # Check if priority column exists
        cursor.execute("PRAGMA table_info(tasks)")
        columns = [col[1] for col in cursor.fetchall()]

        if 'priority' not in columns:
            cursor.execute("ALTER TABLE tasks ADD COLUMN priority INTEGER DEFAULT 2")

        if 'source' not in columns:
            cursor.execute("ALTER TABLE tasks ADD COLUMN source TEXT DEFAULT 'extracted'")

        self.store.conn.commit()

    def get_all_tasks(self, status: Optional[str] = None, limit: int = 100) -> List[Dict]:
        """
        Get all tasks with optional status filter.

        Returns tasks in API-expected format:
        {id, content, assignee, due_date, priority, status, source, created, completed_at}
        """
        tasks = self.store.get_tasks(status=status, limit=limit)

        # Transform to API format
        result = []
        for t in tasks:
            result.append({
                "id": t["id"],
                "content": t["task"],
                "assignee": t.get("who", "Unassigned"),
                "due_date": t.get("due", ""),
                "priority": t.get("priority", 2),
                "status": t.get("status", "pending"),
                "source": t.get("source", "extracted"),
                "created": t.get("created_at", ""),
                "completed_at": t.get("completed_at"),
                # Keep original fields for reference
                "session_id": t.get("session_id", ""),
                "context": t.get("context", ""),
                "meeting_date": t.get("meeting_date", "")
            })

        return result

    def add_task(self, content: str, assignee: str = None, due_date: str = None,
                 priority: int = 2, source: str = "manual") -> int:
        """
        Add a new task via API.

        Maps API parameters to TaskStore format.
        """
        cursor = self.store.conn.cursor()

        # Generate session_id for manual tasks
        session_id = f"manual_{datetime.now().strftime('%Y%m%d_%H%M%S')}"

        try:
            cursor.execute("""
                INSERT INTO tasks (session_id, who, task, due, priority, source, status)
                VALUES (?, ?, ?, ?, ?, ?, 'pending')
            """, (session_id, assignee or "Unassigned", content, due_date or "", priority, source))
            self.store.conn.commit()
            return cursor.lastrowid
        except sqlite3.Error as e:
            print(f"Error adding task: {e}")
            return None

    def update_task(self, task_id: int, **updates) -> bool:
        """
        Update a task with given fields.

        Supported fields: content, assignee, due_date, priority, status
        """
        cursor = self.store.conn.cursor()

        # Map API field names to DB column names
        field_map = {
            "content": "task",
            "assignee": "who",
            "due_date": "due",
            "priority": "priority",
            "status": "status"
        }

        set_clauses = []
        params = []

        for api_field, db_field in field_map.items():
            if api_field in updates:
                set_clauses.append(f"{db_field} = ?")
                params.append(updates[api_field])

        if not set_clauses:
            return False

        params.append(task_id)
        query = f"UPDATE tasks SET {', '.join(set_clauses)} WHERE id = ?"

        cursor.execute(query, params)
        self.store.conn.commit()
        return cursor.rowcount > 0

    def complete_task(self, task_id: int) -> bool:
        """Mark a task as completed"""
        return self.store.complete_task(task_id)

    def delete_task(self, task_id: int) -> bool:
        """Delete a task"""
        return self.store.delete_task(task_id)

    def get_stats(self) -> Dict:
        """Get task statistics"""
        return self.store.get_stats()

    def import_all_extractions(self) -> int:
        """Import tasks from all extraction files"""
        return self.store.import_all_extractions()


# Singleton instance
_instance = None

def get_tasks_db() -> TasksDB:
    """Get singleton TasksDB instance"""
    global _instance
    if _instance is None:
        _instance = TasksDB()
    return _instance


if __name__ == "__main__":
    # Test the wrapper
    db = TasksDB()

    print("=== TasksDB Test ===")

    # Get stats
    stats = db.get_stats()
    print(f"\nStats: {stats}")

    # Get all tasks
    tasks = db.get_all_tasks(limit=5)
    print(f"\nTasks ({len(tasks)}):")
    for t in tasks:
        print(f"  [{t['status']}] {t['assignee']}: {t['content'][:50]}...")

    # Test add task
    task_id = db.add_task(
        content="Test task from TasksDB",
        assignee="Test User",
        priority=3,
        source="test"
    )
    print(f"\nAdded task: {task_id}")

    # Test update
    db.update_task(task_id, content="Updated test task", priority=1)
    print(f"Updated task {task_id}")

    # Test complete
    db.complete_task(task_id)
    print(f"Completed task {task_id}")

    # Test delete
    db.delete_task(task_id)
    print(f"Deleted task {task_id}")

    print("\n=== Test Complete ===")
