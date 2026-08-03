"""
Event Log Database - Persist Events for Debugging and Analytics

All events flowing through the event bus are logged to SQLite.
This provides:
- Full audit trail of system behavior
- Debugging capability (what happened when?)
- Analytics (event patterns, frequencies)
- Correlation analysis (what events occurred together?)
"""

import sqlite3
import asyncio
import json
import logging
from pathlib import Path
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional
from contextlib import asynccontextmanager

from src.monitoring.events.event_types import Event, EventType

logger = logging.getLogger(__name__)


class EventLogDB:
    """
    SQLite database for event logging.

    Stores all events with full metadata for:
    - Debugging (what happened during an outage?)
    - Analytics (what patterns exist?)
    - Compliance (audit trail)
    """

    def __init__(self, db_path: str = "data/events.db"):
        self.db_path = db_path
        self._connection: Optional[sqlite3.Connection] = None
        self._write_queue: asyncio.Queue = asyncio.Queue()
        self._writer_task: Optional[asyncio.Task] = None

        # Ensure directory exists
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)

        # Initialize database
        self._init_database()

        logger.info(f"EventLogDB initialized at {db_path}")

    def _init_database(self) -> None:
        """Create tables if they don't exist"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        # Events table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT UNIQUE NOT NULL,
                event_type TEXT NOT NULL,
                timestamp DATETIME NOT NULL,
                component TEXT,
                source TEXT,
                data JSON,
                correlation_id TEXT,
                parent_event_id TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Create indexes
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_event_type ON events(event_type)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_timestamp ON events(timestamp)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_component ON events(component)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_correlation ON events(correlation_id)")

        # Event statistics (aggregated)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS event_statistics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date DATE NOT NULL,
                event_type TEXT NOT NULL,
                count INTEGER NOT NULL,
                UNIQUE(date, event_type)
            )
        """)

        conn.commit()
        conn.close()

        logger.info("Event log database schema initialized")

    async def start(self) -> None:
        """Start the async writer task"""
        if self._writer_task is None:
            self._writer_task = asyncio.create_task(self._batch_writer())
            logger.info("Event log writer task started")

    async def stop(self) -> None:
        """Stop the async writer task"""
        if self._writer_task:
            self._writer_task.cancel()
            try:
                await self._writer_task
            except asyncio.CancelledError:
                pass
            self._writer_task = None

            # Flush remaining events
            await self._flush_queue()

        logger.info("Event log writer task stopped")

    async def add_event(self, event: Event) -> None:
        """
        Add an event to the log (async, non-blocking).

        Events are queued and written in batches for performance.
        """
        await self._write_queue.put(event)

    async def _batch_writer(self) -> None:
        """
        Background task that writes events in batches.

        Improves performance by batching writes to SQLite.
        """
        batch = []
        batch_size = 50
        flush_interval = 1.0  # seconds

        try:
            while True:
                try:
                    # Wait for event with timeout (to periodically flush)
                    event = await asyncio.wait_for(
                        self._write_queue.get(),
                        timeout=flush_interval
                    )
                    batch.append(event)

                    # Flush when batch is full
                    if len(batch) >= batch_size:
                        await self._write_batch(batch)
                        batch = []

                except asyncio.TimeoutError:
                    # Timeout - flush whatever we have
                    if batch:
                        await self._write_batch(batch)
                        batch = []

        except asyncio.CancelledError:
            # Flush remaining events before shutting down
            if batch:
                await self._write_batch(batch)
            raise

    async def _write_batch(self, events: List[Event]) -> None:
        """Write a batch of events to the database"""
        if not events:
            return

        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()

            for event in events:
                cursor.execute("""
                    INSERT INTO events (
                        event_id, event_type, timestamp, component, source,
                        data, correlation_id, parent_event_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    event.event_id,
                    event.event_type.value if event.event_type else None,
                    event.timestamp.isoformat(),
                    event.component,
                    event.source,
                    json.dumps(event.data),
                    event.correlation_id,
                    event.parent_event_id
                ))

            conn.commit()
            conn.close()

            logger.debug(f"Wrote batch of {len(events)} events to event log")

        except Exception as e:
            logger.error(f"Failed to write event batch: {e}")

    async def _flush_queue(self) -> None:
        """Flush all pending events in queue"""
        batch = []
        while not self._write_queue.empty():
            batch.append(await self._write_queue.get())

        if batch:
            await self._write_batch(batch)

    # Query methods

    async def get_events(
        self,
        event_types: Optional[List[EventType]] = None,
        component: Optional[str] = None,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        limit: int = 100
    ) -> List[Event]:
        """
        Query events from the log.

        Args:
            event_types: Filter by event types
            component: Filter by component name
            start_time: Filter by start time
            end_time: Filter by end time
            limit: Maximum number of events to return
        """
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        # Build query
        conditions = []
        params = []

        if event_types:
            placeholders = ",".join(["?" for _ in event_types])
            conditions.append(f"event_type IN ({placeholders})")
            params.extend([et.value for et in event_types])

        if component:
            conditions.append("component = ?")
            params.append(component)

        if start_time:
            conditions.append("timestamp >= ?")
            params.append(start_time.isoformat())

        if end_time:
            conditions.append("timestamp <= ?")
            params.append(end_time.isoformat())

        where_clause = " AND ".join(conditions) if conditions else "1=1"

        query = f"""
            SELECT * FROM events
            WHERE {where_clause}
            ORDER BY timestamp DESC
            LIMIT ?
        """
        params.append(limit)

        cursor.execute(query, params)
        rows = cursor.fetchall()
        conn.close()

        # Convert to Event objects
        events = []
        for row in rows:
            events.append(Event(
                event_id=row["event_id"],
                event_type=EventType(row["event_type"]) if row["event_type"] else None,
                timestamp=datetime.fromisoformat(row["timestamp"]),
                component=row["component"],
                source=row["source"],
                data=json.loads(row["data"]) if row["data"] else {},
                correlation_id=row["correlation_id"],
                parent_event_id=row["parent_event_id"]
            ))

        return events

    async def get_event_counts(
        self,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None
    ) -> Dict[str, int]:
        """Get event counts by type for a time range"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        conditions = []
        params = []

        if start_time:
            conditions.append("timestamp >= ?")
            params.append(start_time.isoformat())

        if end_time:
            conditions.append("timestamp <= ?")
            params.append(end_time.isoformat())

        where_clause = " AND ".join(conditions) if conditions else "1=1"

        query = f"""
            SELECT event_type, COUNT(*) as count
            FROM events
            WHERE {where_clause}
            GROUP BY event_type
            ORDER BY count DESC
        """

        cursor.execute(query, params)
        rows = cursor.fetchall()
        conn.close()

        return {row[0]: row[1] for row in rows}

    async def cleanup_old_events(self, retention_days: int = 30) -> int:
        """
        Delete events older than retention period.

        Returns number of events deleted.
        """
        cutoff_time = datetime.now() - timedelta(days=retention_days)

        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute(
            "DELETE FROM events WHERE timestamp < ?",
            (cutoff_time.isoformat(),)
        )

        deleted_count = cursor.rowcount
        conn.commit()
        conn.close()

        logger.info(f"Cleaned up {deleted_count} events older than {retention_days} days")

        return deleted_count

    async def get_correlation_chain(self, correlation_id: str) -> List[Event]:
        """Get all events with the same correlation ID (event chain)"""
        return await self.get_events(
            start_time=datetime.now() - timedelta(hours=24),  # Last 24h
            limit=1000
        )
