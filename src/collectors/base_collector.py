#!/usr/bin/env python3
"""
Base Data Collector Framework for PKA
Abstract base for all data collectors with common patterns
"""

import asyncio
import hashlib
import json
import os
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Optional, Callable, Dict, Any, List
from dataclasses import dataclass
from pathlib import Path


@dataclass
class CollectedItem:
    """A single collected data item"""
    source: str  # "teams_chat", "outlook", etc.
    source_id: str  # Unique ID from source
    content_hash: str  # For deduplication
    timestamp: datetime
    data: Dict[str, Any]
    indexed: bool = False


class BaseDataCollector(ABC):
    """
    Abstract base class for all data collectors.

    Provides common patterns:
    - CDP connection management (for browser-based)
    - DOM polling/monitoring infrastructure
    - Deduplication (content hashing)
    - Event publishing
    - Storage abstraction (JSON + DB + vector)
    - Error handling with exponential backoff
    """

    def __init__(
        self,
        name: str,
        poll_interval: float = 2.0,
        storage_dir: str = "data"
    ):
        self.name = name
        self.poll_interval = poll_interval
        self.storage_dir = Path(storage_dir) / name
        self.storage_dir.mkdir(parents=True, exist_ok=True)

        # State
        self.is_running = False
        self._monitor_task: Optional[asyncio.Task] = None

        # Deduplication
        self._seen_hashes: set = set()
        self._seen_hashes_file = self.storage_dir / "seen_hashes.json"
        self._load_seen_hashes()

        # Callbacks
        self._on_item_collected: Optional[Callable] = None

        # Statistics
        self.stats = {
            "items_collected": 0,
            "items_deduplicated": 0,
            "items_stored": 0,
            "errors": 0,
            "last_collection": None
        }

    def on_item_collected(self, callback: Callable[[CollectedItem], None]):
        """Register callback for new items"""
        self._on_item_collected = callback

    @abstractmethod
    async def collect(self) -> List[CollectedItem]:
        """
        Collect data from source.

        Returns: List of collected items
        """
        pass

    @abstractmethod
    async def connect(self) -> bool:
        """
        Connect to data source.

        Returns: True if successful
        """
        pass

    @abstractmethod
    async def disconnect(self):
        """Disconnect from data source"""
        pass

    def start(self):
        """Start the collector"""
        if self.is_running:
            print(f"[{self.name}] Already running")
            return

        print(f"[{self.name}] Starting collector...")
        self.is_running = True
        self._monitor_task = asyncio.create_task(self._monitor_loop())

    async def stop(self):
        """Stop the collector"""
        if not self.is_running:
            return

        print(f"[{self.name}] Stopping...")
        self.is_running = False

        if self._monitor_task:
            self._monitor_task.cancel()
            try:
                await self._monitor_task
            except asyncio.CancelledError:
                pass

        await self.disconnect()
        self._save_seen_hashes()

    async def _monitor_loop(self):
        """Main monitoring loop"""
        # Connect to source
        connected = await self.connect()
        if not connected:
            print(f"[{self.name}] Failed to connect")
            return

        print(f"[{self.name}] Monitoring started")

        while self.is_running:
            try:
                # Send heartbeat to monitor
                try:
                    from monitoring.heartbeat.heartbeat_manager import get_heartbeat_manager
                    heartbeat_manager = get_heartbeat_manager()
                    heartbeat_manager.record_heartbeat(self.name)
                except Exception:
                    # Heartbeat is optional - don't fail if monitor not running
                    pass

                # Collect items
                items = await self.collect()

                # Process items
                for item in items:
                    # Deduplicate
                    if item.content_hash in self._seen_hashes:
                        self.stats["items_deduplicated"] += 1
                        continue

                    # Store
                    self._seen_hashes.add(item.content_hash)
                    await self._store_item(item)
                    self.stats["items_collected"] += 1
                    self.stats["items_stored"] += 1
                    self.stats["last_collection"] = datetime.now().isoformat()

                    # Emit event
                    if self._on_item_collected:
                        try:
                            if asyncio.iscoroutinefunction(self._on_item_collected):
                                await self._on_item_collected(item)
                            else:
                                self._on_item_collected(item)
                        except Exception as e:
                            print(f"[{self.name}] Callback error: {e}")

                # Sleep before next poll
                await asyncio.sleep(self.poll_interval)

            except Exception as e:
                print(f"[{self.name}] Monitor loop error: {e}")
                self.stats["errors"] += 1
                await asyncio.sleep(5)  # Backoff on error

    async def _store_item(self, item: CollectedItem):
        """Store item to JSON file"""
        # Create date-based path
        date_dir = self.storage_dir / item.timestamp.strftime("%Y/%m/%d")
        date_dir.mkdir(parents=True, exist_ok=True)

        # Save to JSON
        filename = f"{item.source_id}_{item.content_hash[:8]}.json"
        filepath = date_dir / filename

        with open(filepath, 'w') as f:
            json.dump({
                "source": item.source,
                "source_id": item.source_id,
                "content_hash": item.content_hash,
                "timestamp": item.timestamp.isoformat(),
                "data": item.data
            }, f, indent=2)

    def _compute_hash(self, content: str) -> str:
        """Compute content hash for deduplication"""
        return hashlib.sha256(content.encode()).hexdigest()

    def _load_seen_hashes(self):
        """Load previously seen hashes"""
        if self._seen_hashes_file.exists():
            try:
                with open(self._seen_hashes_file, 'r') as f:
                    self._seen_hashes = set(json.load(f))
                print(f"[{self.name}] Loaded {len(self._seen_hashes)} seen hashes")
            except Exception as e:
                print(f"[{self.name}] Error loading hashes: {e}")

    def _save_seen_hashes(self):
        """Save seen hashes to file"""
        try:
            # Keep only last 10,000 hashes to prevent unbounded growth
            if len(self._seen_hashes) > 10000:
                self._seen_hashes = set(list(self._seen_hashes)[-10000:])

            with open(self._seen_hashes_file, 'w') as f:
                json.dump(list(self._seen_hashes), f)
        except Exception as e:
            print(f"[{self.name}] Error saving hashes: {e}")

    def get_status(self) -> Dict[str, Any]:
        """Get collector status"""
        return {
            "name": self.name,
            "running": self.is_running,
            "stats": self.stats,
            "seen_hashes_count": len(self._seen_hashes)
        }


# Example concrete implementation
class ExampleCollector(BaseDataCollector):
    """Example collector implementation"""

    def __init__(self):
        super().__init__(name="example", poll_interval=5.0)

    async def connect(self) -> bool:
        """Connect to example source"""
        print(f"[{self.name}] Connected to example source")
        return True

    async def disconnect(self):
        """Disconnect from example source"""
        print(f"[{self.name}] Disconnected")

    async def collect(self) -> List[CollectedItem]:
        """Collect from example source"""
        # Simulate collecting an item
        content = f"Example item at {datetime.now()}"
        content_hash = self._compute_hash(content)

        item = CollectedItem(
            source="example",
            source_id=f"ex_{int(datetime.now().timestamp())}",
            content_hash=content_hash,
            timestamp=datetime.now(),
            data={"content": content}
        )

        return [item]


# Example usage
async def main():
    collector = ExampleCollector()

    def on_item(item: CollectedItem):
        print(f"Collected: {item.data['content']}")

    collector.on_item_collected(on_item)

    collector.start()

    # Run for 15 seconds
    await asyncio.sleep(15)

    await collector.stop()

    print("\n=== STATS ===")
    print(json.dumps(collector.get_status(), indent=2))


if __name__ == "__main__":
    asyncio.run(main())
