#!/usr/bin/env python3
"""
Sources Database for PKA
Tracks collected data items and metadata across all sources
"""

import sqlite3
import json
from datetime import datetime
from typing import Optional, List, Dict, Any
from pathlib import Path


class SourcesDB:
    """
    Central metadata database for all collected data.

    Tracks:
    - Messages (chats, emails, captions)
    - Emails (with thread correlation)
    - Documents
    - Graph nodes and edges
    - Collection status
    """

    def __init__(self, db_path: str = "data/sources.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = None
        self._init_database()

    def _init_database(self):
        """Initialize database schema"""
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row  # Return rows as dicts

        cursor = self.conn.cursor()

        # Messages table (chat, captions, etc.)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT NOT NULL,           -- 'teams_chat', 'teams_meeting', 'slack', etc.
                source_id TEXT NOT NULL,        -- message-id from source
                content_hash TEXT UNIQUE,       -- SHA-256 hash for deduplication
                sender TEXT,
                text TEXT,
                timestamp DATETIME,
                indexed_at DATETIME,
                entities_extracted BOOLEAN DEFAULT 0,
                graph_populated BOOLEAN DEFAULT 0,
                metadata JSON,                  -- Additional metadata as JSON
                UNIQUE(source, source_id)
            )
        """)

        # Emails table (with threading)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS emails (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id TEXT UNIQUE,         -- Email message-id header
                thread_id TEXT,                 -- Thread identifier
                from_addr TEXT,
                to_addrs TEXT,                  -- JSON array
                subject TEXT,
                body TEXT,
                timestamp DATETIME,
                indexed_at DATETIME,
                urgency TEXT,                   -- From email triage
                triaged BOOLEAN DEFAULT 0,
                metadata JSON
            )
        """)

        # Graph nodes table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS graph_nodes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                node_id TEXT UNIQUE,            -- Entity identifier
                node_type TEXT,                 -- 'person', 'task', 'project', etc.
                attributes JSON,                -- Node metadata
                created_at DATETIME,
                updated_at DATETIME
            )
        """)

        # Graph edges table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS graph_edges (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_id TEXT,
                target_id TEXT,
                relationship TEXT,
                attributes JSON,
                confidence REAL,
                created_at DATETIME,
                source_message_id INTEGER,      -- Link back to source message
                FOREIGN KEY(source_id) REFERENCES graph_nodes(node_id),
                FOREIGN KEY(target_id) REFERENCES graph_nodes(node_id),
                FOREIGN KEY(source_message_id) REFERENCES messages(id)
            )
        """)

        # Collection status table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS collection_status (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                collector_name TEXT UNIQUE,
                last_run DATETIME,
                items_collected INTEGER DEFAULT 0,
                last_error TEXT,
                status TEXT                     -- 'running', 'stopped', 'error'
            )
        """)

        # Create indexes
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_messages_source ON messages(source)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_messages_timestamp ON messages(timestamp)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_messages_hash ON messages(content_hash)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_emails_thread ON emails(thread_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_graph_edges_relationship ON graph_edges(relationship)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_graph_edges_source ON graph_edges(source_id)")

        self.conn.commit()

    # === Message Operations ===

    def add_message(
        self,
        source: str,
        source_id: str,
        content_hash: str,
        sender: str,
        text: str,
        timestamp: datetime,
        metadata: Optional[Dict[str, Any]] = None
    ) -> Optional[int]:
        """Add a message to the database"""
        cursor = self.conn.cursor()

        try:
            cursor.execute("""
                INSERT INTO messages (source, source_id, content_hash, sender, text, timestamp, indexed_at, metadata)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                source,
                source_id,
                content_hash,
                sender,
                text,
                timestamp.isoformat(),
                datetime.now().isoformat(),
                json.dumps(metadata) if metadata else None
            ))
            self.conn.commit()
            return cursor.lastrowid

        except sqlite3.IntegrityError:
            # Duplicate message
            return None

    def get_message_by_hash(self, content_hash: str) -> Optional[Dict[str, Any]]:
        """Get message by content hash"""
        cursor = self.conn.cursor()
        cursor.execute("SELECT * FROM messages WHERE content_hash = ?", (content_hash,))
        row = cursor.fetchone()
        return dict(row) if row else None

    def mark_entities_extracted(self, message_id: int):
        """Mark that entities have been extracted from this message"""
        cursor = self.conn.cursor()
        cursor.execute("""
            UPDATE messages SET entities_extracted = 1 WHERE id = ?
        """, (message_id,))
        self.conn.commit()

    def get_unprocessed_messages(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Get messages that haven't had entities extracted yet"""
        cursor = self.conn.cursor()
        cursor.execute("""
            SELECT * FROM messages
            WHERE entities_extracted = 0
            ORDER BY timestamp DESC
            LIMIT ?
        """, (limit,))
        return [dict(row) for row in cursor.fetchall()]

    # === Email Operations ===

    def add_email(
        self,
        message_id: str,
        thread_id: str,
        from_addr: str,
        to_addrs: List[str],
        subject: str,
        body: str,
        timestamp: datetime,
        metadata: Optional[Dict[str, Any]] = None
    ) -> Optional[int]:
        """Add an email to the database"""
        cursor = self.conn.cursor()

        try:
            cursor.execute("""
                INSERT INTO emails (message_id, thread_id, from_addr, to_addrs, subject, body, timestamp, indexed_at, metadata)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                message_id,
                thread_id,
                from_addr,
                json.dumps(to_addrs),
                subject,
                body,
                timestamp.isoformat(),
                datetime.now().isoformat(),
                json.dumps(metadata) if metadata else None
            ))
            self.conn.commit()
            return cursor.lastrowid

        except sqlite3.IntegrityError:
            # Duplicate email
            return None

    def get_email_thread(self, thread_id: str) -> List[Dict[str, Any]]:
        """Get all emails in a thread"""
        cursor = self.conn.cursor()
        cursor.execute("""
            SELECT * FROM emails WHERE thread_id = ? ORDER BY timestamp ASC
        """, (thread_id,))
        return [dict(row) for row in cursor.fetchall()]

    # === Graph Operations ===

    def add_graph_node(
        self,
        node_id: str,
        node_type: str,
        attributes: Dict[str, Any]
    ):
        """Add or update a graph node"""
        cursor = self.conn.cursor()

        cursor.execute("""
            INSERT INTO graph_nodes (node_id, node_type, attributes, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(node_id) DO UPDATE SET
                attributes = excluded.attributes,
                updated_at = excluded.updated_at
        """, (
            node_id,
            node_type,
            json.dumps(attributes),
            datetime.now().isoformat(),
            datetime.now().isoformat()
        ))
        self.conn.commit()

    def add_graph_edge(
        self,
        source_id: str,
        target_id: str,
        relationship: str,
        attributes: Optional[Dict[str, Any]] = None,
        confidence: float = 1.0,
        source_message_id: Optional[int] = None
    ):
        """Add a graph edge"""
        cursor = self.conn.cursor()

        cursor.execute("""
            INSERT INTO graph_edges (source_id, target_id, relationship, attributes, confidence, created_at, source_message_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            source_id,
            target_id,
            relationship,
            json.dumps(attributes) if attributes else None,
            confidence,
            datetime.now().isoformat(),
            source_message_id
        ))
        self.conn.commit()

    # === Collection Status ===

    def update_collector_status(
        self,
        collector_name: str,
        status: str,
        items_collected: Optional[int] = None,
        error: Optional[str] = None
    ):
        """Update collector status"""
        cursor = self.conn.cursor()

        cursor.execute("""
            INSERT INTO collection_status (collector_name, last_run, items_collected, status, last_error)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(collector_name) DO UPDATE SET
                last_run = excluded.last_run,
                items_collected = excluded.items_collected,
                status = excluded.status,
                last_error = excluded.last_error
        """, (
            collector_name,
            datetime.now().isoformat(),
            items_collected,
            status,
            error
        ))
        self.conn.commit()

    def get_collector_status(self, collector_name: str) -> Optional[Dict[str, Any]]:
        """Get collector status"""
        cursor = self.conn.cursor()
        cursor.execute("SELECT * FROM collection_status WHERE collector_name = ?", (collector_name,))
        row = cursor.fetchone()
        return dict(row) if row else None

    # === Statistics ===

    def get_stats(self) -> Dict[str, Any]:
        """Get database statistics"""
        cursor = self.conn.cursor()

        stats = {}

        # Message counts by source
        cursor.execute("""
            SELECT source, COUNT(*) as count
            FROM messages
            GROUP BY source
        """)
        stats["messages_by_source"] = {row[0]: row[1] for row in cursor.fetchall()}

        # Total messages
        cursor.execute("SELECT COUNT(*) FROM messages")
        stats["total_messages"] = cursor.fetchone()[0]

        # Total emails
        cursor.execute("SELECT COUNT(*) FROM emails")
        stats["total_emails"] = cursor.fetchone()[0]

        # Graph size
        cursor.execute("SELECT COUNT(*) FROM graph_nodes")
        stats["graph_nodes"] = cursor.fetchone()[0]

        cursor.execute("SELECT COUNT(*) FROM graph_edges")
        stats["graph_edges"] = cursor.fetchone()[0]

        # Unprocessed messages
        cursor.execute("SELECT COUNT(*) FROM messages WHERE entities_extracted = 0")
        stats["unprocessed_messages"] = cursor.fetchone()[0]

        return stats

    def close(self):
        """Close database connection"""
        if self.conn:
            self.conn.close()


# Example usage
def main():
    db = SourcesDB("data/sources_test.db")

    # Add a message
    msg_id = db.add_message(
        source="teams_chat",
        source_id="msg_123",
        content_hash="abc123",
        sender="Mario",
        text="We need to fix the OAuth bug",
        timestamp=datetime.now(),
        metadata={"chat_type": "group"}
    )

    print(f"Added message: {msg_id}")

    # Get stats
    print("\n=== DATABASE STATS ===")
    print(json.dumps(db.get_stats(), indent=2))

    db.close()


if __name__ == "__main__":
    main()
