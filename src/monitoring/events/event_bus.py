"""
Event Bus - Local Pub/Sub for Autonomous Component Communication

This is the core of the event-driven architecture.
Components publish events without knowing who will consume them.
Subscribers react to events without knowing who published them.

This loose coupling enables autonomous operation - new subscribers
can be added without modifying publishers.
"""

import asyncio
import logging
from typing import Dict, List, Callable, Optional, Set
from collections import defaultdict
from datetime import datetime

from src.monitoring.events.event_types import Event, EventType

logger = logging.getLogger(__name__)


class EventBus:
    """
    Local pub-sub event bus for component communication.

    Responsibilities:
    - Accept event publications from any component
    - Route events to all interested subscribers
    - Log all events for debugging and analytics
    - Handle subscription management

    This is the communication backbone of the autonomous monitoring system.
    """

    def __init__(self, event_log_db: Optional["EventLogDB"] = None):
        # Subscribers: event_type -> list of async callbacks
        self._subscribers: Dict[EventType, List[Callable]] = defaultdict(list)

        # Wildcard subscribers (receive all events)
        self._wildcard_subscribers: List[Callable] = []

        # Event log database (optional - can be added later)
        self._event_log_db = event_log_db

        # Event statistics
        self._event_count: Dict[EventType, int] = defaultdict(int)
        self._total_events = 0
        self._start_time = datetime.now()

        # Error handling
        self._failed_subscribers: Set[str] = set()

        logger.info("EventBus initialized")

    def subscribe(self, event_type: EventType, callback: Callable) -> None:
        """
        Subscribe to a specific event type.

        Args:
            event_type: The type of event to subscribe to
            callback: Async function to call when event occurs
                     Signature: async def callback(event: Event) -> None

        Example:
            event_bus.subscribe(EventType.COMPONENT_FAILED, alert_manager.handle_failure)
        """
        self._subscribers[event_type].append(callback)
        logger.info(
            f"Subscriber {callback.__qualname__} registered for {event_type.value}"
        )

    def subscribe_all(self, callback: Callable) -> None:
        """
        Subscribe to all events (wildcard subscription).

        Useful for:
        - Logging all events
        - Broadcasting to WebSocket
        - General event monitoring

        Args:
            callback: Async function to call for every event
        """
        self._wildcard_subscribers.append(callback)
        logger.info(f"Wildcard subscriber {callback.__qualname__} registered")

    def unsubscribe(self, event_type: EventType, callback: Callable) -> None:
        """Remove a subscription"""
        if callback in self._subscribers[event_type]:
            self._subscribers[event_type].remove(callback)
            logger.info(
                f"Subscriber {callback.__qualname__} unsubscribed from {event_type.value}"
            )

    async def publish(self, event: Event) -> None:
        """
        Publish an event to all subscribers.

        This is async and non-blocking - subscribers are notified concurrently.
        Failed subscribers are logged but don't block other subscribers.

        Args:
            event: The event to publish
        """
        # Update statistics
        self._total_events += 1
        if event.event_type:
            self._event_count[event.event_type] += 1

        # Log event to database (if configured)
        if self._event_log_db:
            try:
                await self._event_log_db.add_event(event)
            except Exception as e:
                logger.error(f"Failed to log event to database: {e}")

        # Get all subscribers for this event type
        specific_subscribers = self._subscribers.get(event.event_type, [])
        all_subscribers = specific_subscribers + self._wildcard_subscribers

        if not all_subscribers:
            logger.debug(
                f"No subscribers for event {event.event_type.value if event.event_type else 'UNKNOWN'}"
            )
            return

        # Notify all subscribers concurrently
        tasks = []
        for callback in all_subscribers:
            task = asyncio.create_task(
                self._safe_notify_subscriber(callback, event)
            )
            tasks.append(task)

        # Wait for all notifications (but don't fail if some do)
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _safe_notify_subscriber(self, callback: Callable, event: Event) -> None:
        """
        Safely notify a subscriber, handling errors gracefully.

        If a subscriber fails repeatedly, we log it but continue.
        This prevents one broken subscriber from breaking the whole system.
        """
        subscriber_name = callback.__qualname__

        try:
            await callback(event)

            # If subscriber was previously failing, mark as recovered
            if subscriber_name in self._failed_subscribers:
                logger.info(f"Subscriber {subscriber_name} recovered")
                self._failed_subscribers.discard(subscriber_name)

        except Exception as e:
            logger.error(
                f"Subscriber {subscriber_name} failed to handle event "
                f"{event.event_type.value if event.event_type else 'UNKNOWN'}: {e}",
                exc_info=True
            )

            # Track failing subscribers
            self._failed_subscribers.add(subscriber_name)

    def get_subscriber_count(self, event_type: Optional[EventType] = None) -> int:
        """Get number of subscribers for a specific event type or all"""
        if event_type:
            return len(self._subscribers.get(event_type, []))
        else:
            total = sum(len(subs) for subs in self._subscribers.values())
            total += len(self._wildcard_subscribers)
            return total

    def get_statistics(self) -> Dict:
        """Get event bus statistics"""
        uptime = (datetime.now() - self._start_time).total_seconds()

        return {
            "total_events": self._total_events,
            "events_per_second": self._total_events / uptime if uptime > 0 else 0,
            "uptime_seconds": uptime,
            "subscriber_count": self.get_subscriber_count(),
            "failed_subscribers": list(self._failed_subscribers),
            "event_counts_by_type": {
                event_type.value: count
                for event_type, count in self._event_count.items()
            }
        }

    def set_event_log_db(self, event_log_db: "EventLogDB") -> None:
        """Set the event log database (can be called after initialization)"""
        self._event_log_db = event_log_db
        logger.info("Event log database connected to event bus")


# Global event bus singleton
_event_bus_instance: Optional[EventBus] = None


def get_event_bus() -> EventBus:
    """
    Get the global event bus instance.

    This is a singleton - there's only one event bus per process.
    All components use the same event bus for communication.
    """
    global _event_bus_instance

    if _event_bus_instance is None:
        _event_bus_instance = EventBus()

    return _event_bus_instance


def init_event_bus(event_log_db: Optional["EventLogDB"] = None) -> EventBus:
    """
    Initialize the global event bus.

    Call this once at application startup.
    """
    global _event_bus_instance

    _event_bus_instance = EventBus(event_log_db=event_log_db)
    logger.info("Global event bus initialized")

    return _event_bus_instance
