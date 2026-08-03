#!/usr/bin/env python3
"""
Insights Database for PKA Chief of Staff

SQLite-based storage for sentiment insights, people profiles, and alerts.
All data stored locally - no cloud dependencies.
"""

import sqlite3
from pathlib import Path
from datetime import datetime, timedelta
from typing import List, Dict, Optional
from contextlib import contextmanager

DB_PATH = Path.home() / ".pka" / "data" / "insights.db"


class InsightsDB:
    """Local SQLite database for insights, people, and alerts"""

    def __init__(self, db_path: Path = None):
        self.db_path = db_path or DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _get_conn(self):
        """Thread-safe connection context manager"""
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self):
        """Initialize database schema"""
        with self._get_conn() as conn:
            conn.executescript('''
                -- Classified insights from all sources
                CREATE TABLE IF NOT EXISTS insights (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_type TEXT NOT NULL,  -- 'chat', 'call', 'jira', 'confluence'
                    source_id TEXT,
                    person TEXT NOT NULL,
                    category TEXT NOT NULL,  -- knowledge, concern, question, followup, todo, disappointment, frustration
                    content TEXT NOT NULL,
                    urgency INTEGER DEFAULT 1,  -- 1-5 scale
                    confidence REAL DEFAULT 0.5,  -- 0.0-1.0
                    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                    requires_followup BOOLEAN DEFAULT 0,
                    followup_due DATETIME,
                    resolved BOOLEAN DEFAULT 0,
                    resolved_at DATETIME
                );

                -- People profiles
                CREATE TABLE IF NOT EXISTS people (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT UNIQUE NOT NULL,
                    role TEXT,
                    team TEXT,
                    sentiment_trend TEXT DEFAULT 'stable',  -- improving, stable, declining
                    last_interaction DATETIME,
                    notes TEXT,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                );

                -- Proactive alerts
                CREATE TABLE IF NOT EXISTS alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    alert_type TEXT NOT NULL,  -- frustration_escalation, unanswered_question, blocked_ticket, etc.
                    severity INTEGER DEFAULT 1,  -- 1-5 scale
                    person TEXT,
                    title TEXT NOT NULL,
                    content TEXT,
                    source_insights TEXT,  -- JSON array of insight IDs
                    created DATETIME DEFAULT CURRENT_TIMESTAMP,
                    acknowledged BOOLEAN DEFAULT 0,
                    acknowledged_at DATETIME,
                    resolved BOOLEAN DEFAULT 0,
                    resolved_at DATETIME
                );

                -- System status alerts
                CREATE TABLE IF NOT EXISTS system_alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    alert_id TEXT UNIQUE NOT NULL,
                    alert_type TEXT NOT NULL,
                    component TEXT NOT NULL,
                    severity INTEGER NOT NULL,  -- 1=INFO, 2=WARNING, 3=ERROR, 4=CRITICAL, 5=EMERGENCY
                    title TEXT NOT NULL,
                    message TEXT NOT NULL,
                    error_trace TEXT,
                    error_count INTEGER DEFAULT 1,
                    first_occurrence DATETIME NOT NULL,
                    last_occurrence DATETIME NOT NULL,
                    recovery_attempted BOOLEAN DEFAULT 0,
                    recovery_strategy TEXT,
                    recovery_success BOOLEAN DEFAULT 0,
                    acknowledged BOOLEAN DEFAULT 0,
                    resolved BOOLEAN DEFAULT 0,
                    resolved_at DATETIME
                );

                -- Follow-up items
                CREATE TABLE IF NOT EXISTS followups (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    person TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    context TEXT,
                    source_type TEXT,
                    source_id TEXT,
                    due_date DATETIME,
                    priority INTEGER DEFAULT 2,  -- 1=low, 2=medium, 3=high
                    created DATETIME DEFAULT CURRENT_TIMESTAMP,
                    completed BOOLEAN DEFAULT 0,
                    completed_at DATETIME
                );

                -- Create indexes for performance
                CREATE INDEX IF NOT EXISTS idx_insights_person ON insights(person);
                CREATE INDEX IF NOT EXISTS idx_insights_category ON insights(category);
                CREATE INDEX IF NOT EXISTS idx_insights_timestamp ON insights(timestamp);
                CREATE INDEX IF NOT EXISTS idx_insights_resolved ON insights(resolved);
                CREATE INDEX IF NOT EXISTS idx_alerts_ack ON alerts(acknowledged);
                CREATE INDEX IF NOT EXISTS idx_alerts_severity ON alerts(severity DESC);
                CREATE INDEX IF NOT EXISTS idx_followups_due ON followups(due_date);
                CREATE INDEX IF NOT EXISTS idx_followups_completed ON followups(completed);
                CREATE INDEX IF NOT EXISTS idx_system_alerts_component ON system_alerts(component);
                CREATE INDEX IF NOT EXISTS idx_system_alerts_severity ON system_alerts(severity DESC);
                CREATE INDEX IF NOT EXISTS idx_system_alerts_resolved ON system_alerts(resolved);
                CREATE INDEX IF NOT EXISTS idx_system_alerts_timestamp ON system_alerts(last_occurrence DESC);
            ''')

    # =========== INSIGHTS ===========

    def add_insight(self, source_type: str, person: str, category: str,
                   content: str, urgency: int = 1, confidence: float = 0.5,
                   source_id: str = None, requires_followup: bool = False,
                   followup_due: datetime = None) -> int:
        """Add a classified insight"""
        with self._get_conn() as conn:
            cursor = conn.execute('''
                INSERT INTO insights (source_type, source_id, person, category,
                    content, urgency, confidence, requires_followup, followup_due)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (source_type, source_id, person, category, content, urgency,
                  confidence, requires_followup, followup_due))

            # Auto-update or create person record
            conn.execute('''
                INSERT INTO people (name, last_interaction)
                VALUES (?, CURRENT_TIMESTAMP)
                ON CONFLICT(name) DO UPDATE SET last_interaction = CURRENT_TIMESTAMP
            ''', (person,))

            return cursor.lastrowid

    def get_insights_by_person(self, person: str, limit: int = 50,
                               include_resolved: bool = False) -> List[Dict]:
        """Get insights for a specific person"""
        with self._get_conn() as conn:
            query = '''
                SELECT * FROM insights
                WHERE person = ? {}
                ORDER BY timestamp DESC LIMIT ?
            '''.format("" if include_resolved else "AND resolved = 0")
            cursor = conn.execute(query, (person, limit))
            return [dict(row) for row in cursor.fetchall()]

    def get_insights_by_category(self, category: str, days: int = 7,
                                 limit: int = 100) -> List[Dict]:
        """Get insights by category within time window"""
        with self._get_conn() as conn:
            cursor = conn.execute('''
                SELECT * FROM insights
                WHERE category = ? AND timestamp >= datetime('now', ?)
                ORDER BY urgency DESC, timestamp DESC LIMIT ?
            ''', (category, f'-{days} days', limit))
            return [dict(row) for row in cursor.fetchall()]

    def get_open_concerns(self, limit: int = 50) -> List[Dict]:
        """Get unresolved concerns, frustrations, and disappointments"""
        with self._get_conn() as conn:
            cursor = conn.execute('''
                SELECT * FROM insights
                WHERE category IN ('concern', 'frustration', 'disappointment')
                AND resolved = 0
                ORDER BY urgency DESC, timestamp DESC
                LIMIT ?
            ''', (limit,))
            return [dict(row) for row in cursor.fetchall()]

    def get_unanswered_questions(self, hours_threshold: int = 24) -> List[Dict]:
        """Get questions that haven't been answered within threshold"""
        with self._get_conn() as conn:
            cursor = conn.execute('''
                SELECT * FROM insights
                WHERE category = 'question' AND resolved = 0
                AND timestamp < datetime('now', ?)
                ORDER BY timestamp ASC
            ''', (f'-{hours_threshold} hours',))
            return [dict(row) for row in cursor.fetchall()]

    def resolve_insight(self, insight_id: int):
        """Mark an insight as resolved"""
        with self._get_conn() as conn:
            conn.execute('''
                UPDATE insights SET resolved = 1, resolved_at = CURRENT_TIMESTAMP
                WHERE id = ?
            ''', (insight_id,))

    def get_sentiment_summary(self, days: int = 7) -> Dict:
        """Get sentiment category counts for the last N days"""
        with self._get_conn() as conn:
            cursor = conn.execute('''
                SELECT category, COUNT(*) as count
                FROM insights
                WHERE timestamp >= datetime('now', ?)
                GROUP BY category
                ORDER BY count DESC
            ''', (f'-{days} days',))

            by_category = {row['category']: row['count'] for row in cursor.fetchall()}

            # Get by person
            cursor = conn.execute('''
                SELECT person, category, COUNT(*) as count
                FROM insights
                WHERE timestamp >= datetime('now', ?)
                GROUP BY person, category
                ORDER BY person, count DESC
            ''', (f'-{days} days',))

            by_person = {}
            for row in cursor.fetchall():
                if row['person'] not in by_person:
                    by_person[row['person']] = {}
                by_person[row['person']][row['category']] = row['count']

            return {
                'by_category': by_category,
                'by_person': by_person,
                'days': days
            }

    # =========== PEOPLE ===========

    def get_person(self, name: str) -> Optional[Dict]:
        """Get a person's profile"""
        with self._get_conn() as conn:
            cursor = conn.execute('SELECT * FROM people WHERE name = ?', (name,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_all_people(self) -> List[Dict]:
        """Get all people profiles"""
        with self._get_conn() as conn:
            cursor = conn.execute('''
                SELECT p.*,
                    (SELECT COUNT(*) FROM insights i WHERE i.person = p.name
                     AND i.category IN ('concern', 'frustration', 'disappointment')
                     AND i.resolved = 0) as open_concerns,
                    (SELECT COUNT(*) FROM insights i WHERE i.person = p.name
                     AND i.category = 'question' AND i.resolved = 0) as open_questions
                FROM people p
                ORDER BY p.last_interaction DESC
            ''')
            return [dict(row) for row in cursor.fetchall()]

    def update_person(self, name: str, role: str = None, team: str = None,
                     sentiment_trend: str = None, notes: str = None):
        """Update a person's profile"""
        updates = []
        params = []
        if role is not None:
            updates.append("role = ?")
            params.append(role)
        if team is not None:
            updates.append("team = ?")
            params.append(team)
        if sentiment_trend is not None:
            updates.append("sentiment_trend = ?")
            params.append(sentiment_trend)
        if notes is not None:
            updates.append("notes = ?")
            params.append(notes)

        if updates:
            params.append(name)
            with self._get_conn() as conn:
                conn.execute(f'''
                    UPDATE people SET {", ".join(updates)}
                    WHERE name = ?
                ''', params)

    def get_concerns_by_person(self, person: str, limit: int = 20) -> List[Dict]:
        """Get open concerns for a specific person"""
        with self._get_conn() as conn:
            cursor = conn.execute('''
                SELECT * FROM insights
                WHERE person = ?
                AND category IN ('concern', 'frustration', 'disappointment')
                AND resolved = 0
                ORDER BY urgency DESC, timestamp DESC
                LIMIT ?
            ''', (person, limit))
            return [dict(row) for row in cursor.fetchall()]

    # =========== ALERTS ===========

    def add_alert(self, alert_type: str, title: str, severity: int = 1,
                 person: str = None, content: str = None,
                 source_insights: List[int] = None) -> int:
        """Add a new alert"""
        import json
        source_json = json.dumps(source_insights) if source_insights else None

        with self._get_conn() as conn:
            cursor = conn.execute('''
                INSERT INTO alerts (alert_type, severity, person, title, content, source_insights)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (alert_type, severity, person, title, content, source_json))
            return cursor.lastrowid

    def get_active_alerts(self) -> List[Dict]:
        """Get all unacknowledged alerts"""
        with self._get_conn() as conn:
            cursor = conn.execute('''
                SELECT * FROM alerts
                WHERE acknowledged = 0
                ORDER BY severity DESC, created DESC
            ''')
            return [dict(row) for row in cursor.fetchall()]

    def acknowledge_alert(self, alert_id: int):
        """Acknowledge an alert"""
        with self._get_conn() as conn:
            conn.execute('''
                UPDATE alerts SET acknowledged = 1, acknowledged_at = CURRENT_TIMESTAMP
                WHERE id = ?
            ''', (alert_id,))

    def resolve_alert(self, alert_id: int):
        """Resolve an alert"""
        with self._get_conn() as conn:
            conn.execute('''
                UPDATE alerts SET resolved = 1, resolved_at = CURRENT_TIMESTAMP,
                    acknowledged = 1, acknowledged_at = COALESCE(acknowledged_at, CURRENT_TIMESTAMP)
                WHERE id = ?
            ''', (alert_id,))

    # =========== SYSTEM ALERTS ===========

    def add_system_alert(self, alert_id: str, alert_type: str, component: str,
                        severity: int, title: str, message: str,
                        error_trace: str = None, error_count: int = 1,
                        first_occurrence: datetime = None,
                        last_occurrence: datetime = None,
                        recovery_attempted: bool = False,
                        recovery_strategy: str = None,
                        recovery_success: bool = False) -> int:
        """Add or update a system alert"""
        import json
        if first_occurrence is None:
            first_occurrence = datetime.now()
        if last_occurrence is None:
            last_occurrence = datetime.now()

        with self._get_conn() as conn:
            # Try to update existing alert first (aggregation)
            cursor = conn.execute('''
                UPDATE system_alerts
                SET error_count = error_count + ?,
                    last_occurrence = ?,
                    recovery_attempted = ?,
                    recovery_strategy = ?,
                    recovery_success = ?
                WHERE alert_id = ? AND resolved = 0
            ''', (error_count, last_occurrence, recovery_attempted,
                  recovery_strategy, recovery_success, alert_id))

            if cursor.rowcount == 0:
                # Create new alert
                cursor = conn.execute('''
                    INSERT INTO system_alerts (
                        alert_id, alert_type, component, severity, title, message,
                        error_trace, error_count, first_occurrence, last_occurrence,
                        recovery_attempted, recovery_strategy, recovery_success
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''', (alert_id, alert_type, component, severity, title, message,
                      error_trace, error_count, first_occurrence, last_occurrence,
                      recovery_attempted, recovery_strategy, recovery_success))
                return cursor.lastrowid

            return cursor.lastrowid

    async def get_active_system_alerts(self) -> List[Dict]:
        """Get all active (unresolved) system alerts"""
        with self._get_conn() as conn:
            cursor = conn.execute('''
                SELECT * FROM system_alerts
                WHERE resolved = 0
                ORDER BY severity DESC, last_occurrence DESC
            ''')
            return [dict(row) for row in cursor.fetchall()]

    def get_system_alerts_by_component(self, component: str,
                                      include_resolved: bool = False) -> List[Dict]:
        """Get system alerts for a specific component"""
        with self._get_conn() as conn:
            query = '''
                SELECT * FROM system_alerts
                WHERE component = ? {}
                ORDER BY last_occurrence DESC
            '''.format("" if include_resolved else "AND resolved = 0")
            cursor = conn.execute(query, (component,))
            return [dict(row) for row in cursor.fetchall()]

    def resolve_system_alert(self, alert_id: str):
        """Resolve a system alert"""
        with self._get_conn() as conn:
            conn.execute('''
                UPDATE system_alerts
                SET resolved = 1, resolved_at = CURRENT_TIMESTAMP
                WHERE alert_id = ?
            ''', (alert_id,))

    def acknowledge_system_alert(self, alert_id: str):
        """Acknowledge a system alert"""
        with self._get_conn() as conn:
            conn.execute('''
                UPDATE system_alerts SET acknowledged = 1
                WHERE alert_id = ?
            ''', (alert_id,))

    # =========== FOLLOWUPS ===========

    def add_followup(self, person: str, topic: str, context: str = None,
                    due_date: datetime = None, priority: int = 2,
                    source_type: str = None, source_id: str = None) -> int:
        """Add a follow-up item"""
        with self._get_conn() as conn:
            cursor = conn.execute('''
                INSERT INTO followups (person, topic, context, due_date, priority,
                    source_type, source_id)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (person, topic, context, due_date, priority, source_type, source_id))
            return cursor.lastrowid

    def get_pending_followups(self, include_overdue: bool = True) -> List[Dict]:
        """Get pending follow-ups"""
        with self._get_conn() as conn:
            query = '''
                SELECT *,
                    CASE WHEN due_date < datetime('now') THEN 1 ELSE 0 END as is_overdue
                FROM followups
                WHERE completed = 0
                ORDER BY
                    CASE WHEN due_date < datetime('now') THEN 0 ELSE 1 END,
                    priority DESC, due_date ASC
            '''
            cursor = conn.execute(query)
            return [dict(row) for row in cursor.fetchall()]

    def complete_followup(self, followup_id: int):
        """Mark a follow-up as complete"""
        with self._get_conn() as conn:
            conn.execute('''
                UPDATE followups SET completed = 1, completed_at = CURRENT_TIMESTAMP
                WHERE id = ?
            ''', (followup_id,))

    # =========== STATISTICS ===========

    def get_daily_stats(self, date: datetime = None) -> Dict:
        """Get statistics for a specific day"""
        if date is None:
            date = datetime.now()
        date_str = date.strftime('%Y-%m-%d')

        with self._get_conn() as conn:
            # Insights count by category
            cursor = conn.execute('''
                SELECT category, COUNT(*) as count
                FROM insights
                WHERE date(timestamp) = ?
                GROUP BY category
            ''', (date_str,))
            insights_by_category = {row['category']: row['count']
                                   for row in cursor.fetchall()}

            # Alerts created
            cursor = conn.execute('''
                SELECT COUNT(*) as count FROM alerts
                WHERE date(created) = ?
            ''', (date_str,))
            alerts_created = cursor.fetchone()['count']

            # Followups due
            cursor = conn.execute('''
                SELECT COUNT(*) as count FROM followups
                WHERE date(due_date) = ? AND completed = 0
            ''', (date_str,))
            followups_due = cursor.fetchone()['count']

            return {
                'date': date_str,
                'insights_by_category': insights_by_category,
                'alerts_created': alerts_created,
                'followups_due': followups_due
            }


# Singleton instance for convenience
_db_instance = None

def get_db() -> InsightsDB:
    """Get or create database instance"""
    global _db_instance
    if _db_instance is None:
        _db_instance = InsightsDB()
    return _db_instance
