#!/usr/bin/env python3
"""
Collector Manager for PKA
Orchestrates multiple data collectors with health monitoring
"""

import asyncio
from typing import Dict, List, Optional, Any
from datetime import datetime

from collectors.base_collector import BaseDataCollector, CollectedItem


class CollectorManager:
    """
    Manages multiple data collectors.

    Features:
    - Start/stop individual collectors
    - Health monitoring (each collector reports status)
    - Graceful degradation (if one fails, others continue)
    - Rate limiting (don't overwhelm browser)
    - Centralized event publishing
    """

    def __init__(self):
        self.collectors: Dict[str, BaseDataCollector] = {}
        self.is_running = False
        self._health_check_task: Optional[asyncio.Task] = None

        # Callbacks
        self._on_item_collected: Optional[callable] = None

        # Statistics
        self.stats = {
            "start_time": None,
            "total_items_collected": 0,
            "collectors_running": 0,
            "collectors_failed": 0
        }

    def register_collector(self, collector: BaseDataCollector):
        """Register a collector"""
        self.collectors[collector.name] = collector

        # Forward item collected events
        collector.on_item_collected(self._handle_item_collected)

        print(f"[CollectorManager] Registered collector: {collector.name}")

    def on_item_collected(self, callback: callable):
        """Register callback for collected items"""
        self._on_item_collected = callback

    def start_all(self):
        """Start all registered collectors"""
        if self.is_running:
            print("[CollectorManager] Already running")
            return

        print("[CollectorManager] Starting all collectors...")
        self.is_running = True
        self.stats["start_time"] = datetime.now().isoformat()

        # Start each collector
        for name, collector in self.collectors.items():
            try:
                collector.start()
                print(f"[CollectorManager] Started: {name}")
            except Exception as e:
                print(f"[CollectorManager] Failed to start {name}: {e}")
                self.stats["collectors_failed"] += 1

        # Start health monitoring
        self._health_check_task = asyncio.create_task(self._health_check_loop())

        print(f"[CollectorManager] Started {len(self.collectors)} collectors")

    async def stop_all(self):
        """Stop all collectors"""
        if not self.is_running:
            return

        print("[CollectorManager] Stopping all collectors...")
        self.is_running = False

        # Stop health monitoring
        if self._health_check_task:
            self._health_check_task.cancel()
            try:
                await self._health_check_task
            except asyncio.CancelledError:
                pass

        # Stop each collector
        for name, collector in self.collectors.items():
            try:
                await collector.stop()
                print(f"[CollectorManager] Stopped: {name}")
            except Exception as e:
                print(f"[CollectorManager] Error stopping {name}: {e}")

    def start_collector(self, name: str) -> bool:
        """Start a specific collector"""
        if name not in self.collectors:
            print(f"[CollectorManager] Unknown collector: {name}")
            return False

        try:
            self.collectors[name].start()
            print(f"[CollectorManager] Started: {name}")
            return True
        except Exception as e:
            print(f"[CollectorManager] Failed to start {name}: {e}")
            return False

    async def stop_collector(self, name: str) -> bool:
        """Stop a specific collector"""
        if name not in self.collectors:
            print(f"[CollectorManager] Unknown collector: {name}")
            return False

        try:
            await self.collectors[name].stop()
            print(f"[CollectorManager] Stopped: {name}")
            return True
        except Exception as e:
            print(f"[CollectorManager] Error stopping {name}: {e}")
            return False

    async def _health_check_loop(self):
        """Monitor collector health"""
        while self.is_running:
            try:
                running = 0
                failed = 0

                for name, collector in self.collectors.items():
                    status = collector.get_status()
                    if status["running"]:
                        running += 1
                    else:
                        failed += 1

                self.stats["collectors_running"] = running
                self.stats["collectors_failed"] = failed

                # Sleep before next check
                await asyncio.sleep(30)  # Check every 30 seconds

            except Exception as e:
                print(f"[CollectorManager] Health check error: {e}")
                await asyncio.sleep(30)

    def _handle_item_collected(self, item: CollectedItem):
        """Handle item collected from any collector"""
        self.stats["total_items_collected"] += 1

        # Forward to registered callback
        if self._on_item_collected:
            try:
                if asyncio.iscoroutinefunction(self._on_item_collected):
                    asyncio.create_task(self._on_item_collected(item))
                else:
                    self._on_item_collected(item)
            except Exception as e:
                print(f"[CollectorManager] Callback error: {e}")

    def get_status(self) -> Dict[str, Any]:
        """Get overall status"""
        collector_statuses = {}
        for name, collector in self.collectors.items():
            collector_statuses[name] = collector.get_status()

        return {
            "manager_running": self.is_running,
            "stats": self.stats,
            "collectors": collector_statuses
        }

    def handle_source_unavailable(self, source: str):
        """Handle a data source becoming unavailable"""
        print(f"[CollectorManager] Source unavailable: {source}")

        # Attempt to restart collector
        if source in self.collectors:
            print(f"[CollectorManager] Attempting to restart {source}...")
            asyncio.create_task(self._restart_collector(source))

    async def _restart_collector(self, name: str):
        """Restart a collector after failure"""
        if name not in self.collectors:
            return

        # Stop
        await self.stop_collector(name)

        # Wait a bit
        await asyncio.sleep(5)

        # Restart
        self.start_collector(name)


# Example usage
async def main():
    from collectors.teams_chat_collector import TeamsChatCollector

    manager = CollectorManager()

    # Register collectors
    teams_collector = TeamsChatCollector(cdp_port=9222)
    manager.register_collector(teams_collector)

    # Set up callback
    def on_item(item: CollectedItem):
        print(f"[{item.source}] Collected: {item.data.get('sender', 'Unknown')}")

    manager.on_item_collected(on_item)

    # Start all
    manager.start_all()

    # Run for 60 seconds
    await asyncio.sleep(60)

    # Stop all
    await manager.stop_all()

    print("\n=== MANAGER STATUS ===")
    import json
    print(json.dumps(manager.get_status(), indent=2, default=str))


if __name__ == "__main__":
    asyncio.run(main())
