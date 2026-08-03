#!/usr/bin/env python3
"""
Meeting Event Bus for Real-Time Communication
Uses a shared file for inter-process communication between caption monitor and web app
"""
import asyncio
import json
import os
from datetime import datetime
from typing import Dict, List, Optional, Any
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
import fcntl

# Shared event file location
EVENT_FILE = "/tmp/pka_meeting_events.json"
STATE_FILE = "/tmp/pka_meeting_state.json"


class MeetingEventType(str, Enum):
    """Types of meeting events"""
    MEETING_STARTED = "meeting_started"
    MEETING_ENDED = "meeting_ended"
    CAPTION = "caption"
    SPEAKER_JOINED = "speaker_joined"
    SUMMARY_READY = "summary_ready"
    STATUS_UPDATE = "status_update"


@dataclass
class MeetingEvent:
    """A meeting event"""
    event_type: MeetingEventType
    timestamp: str
    session_id: str
    data: Dict[str, Any]

    def to_dict(self) -> dict:
        return {
            "event_type": self.event_type.value if isinstance(self.event_type, MeetingEventType) else self.event_type,
            "timestamp": self.timestamp,
            "session_id": self.session_id,
            "data": self.data
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict())


class MeetingEventBus:
    """
    Event bus using shared files for inter-process communication.
    Works across multiple Python processes (caption monitor + web app).
    """
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True
        self._subscribers: List[asyncio.Queue] = []
        self._last_read_position = 0
        self._current_session: Optional[str] = None
        self._current_meeting_title: Optional[str] = None

        # Initialize files if they don't exist
        if not os.path.exists(EVENT_FILE):
            self._write_events([])
        if not os.path.exists(STATE_FILE):
            self._write_state({})

    def _write_events(self, events: List[dict]):
        """Write events to shared file with locking"""
        try:
            with open(EVENT_FILE, 'w') as f:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX)
                json.dump(events, f)
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        except Exception as e:
            print(f"[EventBus] Error writing events: {e}")

    def _read_events(self) -> List[dict]:
        """Read events from shared file"""
        try:
            if not os.path.exists(EVENT_FILE):
                return []
            with open(EVENT_FILE, 'r') as f:
                fcntl.flock(f.fileno(), fcntl.LOCK_SH)
                data = json.load(f)
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
                return data
        except Exception as e:
            return []

    def _append_event(self, event: dict):
        """Append event to shared file"""
        events = self._read_events()
        events.append(event)
        # Keep last 500 events
        if len(events) > 500:
            events = events[-500:]
        self._write_events(events)

    def _write_state(self, state: dict):
        """Write current meeting state"""
        try:
            with open(STATE_FILE, 'w') as f:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX)
                json.dump(state, f)
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        except Exception as e:
            print(f"[EventBus] Error writing state: {e}")

    def _read_state(self) -> dict:
        """Read current meeting state"""
        try:
            if not os.path.exists(STATE_FILE):
                return {}
            with open(STATE_FILE, 'r') as f:
                fcntl.flock(f.fileno(), fcntl.LOCK_SH)
                data = json.load(f)
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
                return data
        except Exception as e:
            return {}

    async def subscribe(self) -> asyncio.Queue:
        """Subscribe to meeting events. Returns a queue to receive events."""
        queue = asyncio.Queue(maxsize=100)
        self._subscribers.append(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue):
        """Unsubscribe from meeting events"""
        if queue in self._subscribers:
            self._subscribers.remove(queue)

    async def publish(self, event: MeetingEvent):
        """Publish an event - writes to shared file"""
        event_dict = event.to_dict()
        self._append_event(event_dict)

        # Also notify local subscribers
        for queue in self._subscribers:
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass

    async def publish_meeting_started(
        self,
        session_id: str,
        title: str,
        attendees: List[str] = None,
        scheduled_start: str = None,
        scheduled_end: str = None
    ):
        """Publish a meeting started event"""
        self._current_session = session_id
        self._current_meeting_title = title

        # Update state
        self._write_state({
            "in_meeting": True,
            "session_id": session_id,
            "title": title,
            "attendees": attendees or [],
            "start_time": datetime.now().isoformat()
        })

        event = MeetingEvent(
            event_type=MeetingEventType.MEETING_STARTED,
            timestamp=datetime.now().isoformat(),
            session_id=session_id,
            data={
                "title": title,
                "attendees": attendees or [],
                "scheduled_start": scheduled_start,
                "scheduled_end": scheduled_end
            }
        )
        await self.publish(event)

    async def publish_caption(
        self,
        session_id: str,
        speaker: str,
        text: str
    ):
        """Publish a caption event"""
        event = MeetingEvent(
            event_type=MeetingEventType.CAPTION,
            timestamp=datetime.now().isoformat(),
            session_id=session_id,
            data={
                "speaker": speaker,
                "text": text
            }
        )
        await self.publish(event)

    async def publish_meeting_ended(
        self,
        session_id: str,
        duration_seconds: float,
        speaker_count: int,
        word_count: int
    ):
        """Publish a meeting ended event"""
        # Update state
        self._write_state({
            "in_meeting": False,
            "session_id": session_id,
            "title": self._current_meeting_title,
            "duration_seconds": duration_seconds,
            "speaker_count": speaker_count,
            "word_count": word_count
        })

        event = MeetingEvent(
            event_type=MeetingEventType.MEETING_ENDED,
            timestamp=datetime.now().isoformat(),
            session_id=session_id,
            data={
                "title": self._current_meeting_title,
                "duration_seconds": duration_seconds,
                "speaker_count": speaker_count,
                "word_count": word_count
            }
        )
        await self.publish(event)
        self._current_session = None
        self._current_meeting_title = None

    async def publish_summary(
        self,
        session_id: str,
        summary: Dict[str, Any]
    ):
        """Publish a meeting summary event"""
        event = MeetingEvent(
            event_type=MeetingEventType.SUMMARY_READY,
            timestamp=datetime.now().isoformat(),
            session_id=session_id,
            data=summary
        )
        await self.publish(event)

    async def publish_status(self, status: str, details: str = None):
        """Publish a status update"""
        event = MeetingEvent(
            event_type=MeetingEventType.STATUS_UPDATE,
            timestamp=datetime.now().isoformat(),
            session_id=self._current_session or "system",
            data={
                "status": status,
                "details": details
            }
        )
        await self.publish(event)

    def get_recent_events(self, count: int = 50) -> List[MeetingEvent]:
        """Get recent events from shared file"""
        events = self._read_events()
        return [
            MeetingEvent(
                event_type=e.get('event_type', 'unknown'),
                timestamp=e.get('timestamp', ''),
                session_id=e.get('session_id', ''),
                data=e.get('data', {})
            )
            for e in events[-count:]
        ]

    def get_new_events(self, since_index: int = 0) -> tuple[List[dict], int]:
        """Get new events since last read. Returns (events, new_index)"""
        events = self._read_events()
        new_events = events[since_index:]
        return new_events, len(events)

    def get_current_session(self) -> Optional[str]:
        """Get current active session ID"""
        state = self._read_state()
        return state.get('session_id') if state.get('in_meeting') else None

    def is_in_meeting(self) -> bool:
        """Check if currently in a meeting"""
        state = self._read_state()
        return state.get('in_meeting', False)

    def get_meeting_state(self) -> dict:
        """Get full meeting state"""
        return self._read_state()


# Singleton accessor
_event_bus: Optional[MeetingEventBus] = None


def get_event_bus() -> MeetingEventBus:
    """Get the singleton event bus instance"""
    global _event_bus
    if _event_bus is None:
        _event_bus = MeetingEventBus()
    return _event_bus
