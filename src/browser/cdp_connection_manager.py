#!/usr/bin/env python3
"""
CDP Connection Manager with Circuit Breaker Pattern
Robust CDP connection management for 24/7 operation
"""

import asyncio
from datetime import datetime, timedelta
from typing import Optional, Dict, Callable
from enum import Enum
from dataclasses import dataclass
from playwright.async_api import Browser, BrowserContext, Page, async_playwright


class CircuitState(Enum):
    CLOSED = "closed"      # Normal operation
    OPEN = "open"          # Too many failures, reject immediately
    HALF_OPEN = "half_open"  # Testing if service recovered


class CircuitBreakerOpenError(Exception):
    """Raised when circuit breaker is open"""
    pass


@dataclass
class CDPConnection:
    profile: str
    port: int
    browser: Optional[Browser] = None
    context: Optional[BrowserContext] = None
    page: Optional[Page] = None
    connected: bool = False
    last_ping: Optional[datetime] = None


class CircuitBreaker:
    """
    Circuit breaker to prevent reconnect storms.

    States:
    - CLOSED: Normal operation
    - OPEN: Too many failures, reject for timeout period
    - HALF_OPEN: Testing recovery with limited attempts
    """

    def __init__(
        self,
        failure_threshold: int = 3,
        timeout_seconds: float = 60.0,
        half_open_attempts: int = 1
    ):
        self.failure_threshold = failure_threshold
        self.timeout_seconds = timeout_seconds
        self.half_open_attempts = half_open_attempts

        self.state = CircuitState.CLOSED
        self.failure_count = 0
        self.last_failure_time: Optional[datetime] = None
        self.half_open_attempt_count = 0

    def record_failure(self):
        """Record a failure and potentially open circuit"""
        self.failure_count += 1
        self.last_failure_time = datetime.now()

        if self.state == CircuitState.HALF_OPEN:
            # Failed while testing, go back to OPEN
            self.state = CircuitState.OPEN
            print(f"[CircuitBreaker] HALF_OPEN test failed, back to OPEN")

        elif self.failure_count >= self.failure_threshold:
            self.state = CircuitState.OPEN
            print(f"[CircuitBreaker] OPEN (failures: {self.failure_count})")

    def record_success(self):
        """Record success and close circuit"""
        if self.state == CircuitState.HALF_OPEN:
            print(f"[CircuitBreaker] HALF_OPEN test succeeded, closing circuit")

        self.state = CircuitState.CLOSED
        self.failure_count = 0
        self.half_open_attempt_count = 0

    def should_attempt_reconnect(self) -> bool:
        """Check if we should try to reconnect"""
        if self.state == CircuitState.CLOSED:
            return True

        if self.state == CircuitState.OPEN:
            # Check if timeout has elapsed
            if self.last_failure_time:
                elapsed = (datetime.now() - self.last_failure_time).total_seconds()
                if elapsed >= self.timeout_seconds:
                    self.state = CircuitState.HALF_OPEN
                    self.half_open_attempt_count = 0
                    print(f"[CircuitBreaker] Timeout elapsed, moving to HALF_OPEN")
                    return True
            return False

        if self.state == CircuitState.HALF_OPEN:
            if self.half_open_attempt_count < self.half_open_attempts:
                self.half_open_attempt_count += 1
                return True
            return False

        return False


class CDPConnectionManager:
    """
    Manages CDP connections with resilience patterns:
    - Circuit breaker (prevent rapid reconnect storms)
    - Connection pooling (reuse Playwright instances)
    - Health monitoring (websocket ping/pong)
    - Graceful degradation (continue without captions)
    """

    def __init__(
        self,
        health_check_interval: float = 5.0,
        ping_timeout: float = 5.0
    ):
        self.health_check_interval = health_check_interval
        self.ping_timeout = ping_timeout

        self.connections: Dict[str, CDPConnection] = {}
        self.circuit_breakers: Dict[str, CircuitBreaker] = {}
        self.playwright_instances: Dict[str, any] = {}  # Reuse to prevent leaks

        self.is_running = False
        self._health_check_task: Optional[asyncio.Task] = None

        # Callbacks
        self._on_connection_lost: Optional[Callable] = None
        self._on_connection_restored: Optional[Callable] = None

    def on_connection_lost(self, callback: Callable):
        """Register callback for connection loss"""
        self._on_connection_lost = callback

    def on_connection_restored(self, callback: Callable):
        """Register callback for connection restored"""
        self._on_connection_restored = callback

    async def connect(self, profile: str, port: int) -> CDPConnection:
        """
        Connect to Chrome via CDP with circuit breaker protection.
        Raises CircuitBreakerOpenError if circuit is open.
        """
        # Get or create circuit breaker
        if profile not in self.circuit_breakers:
            self.circuit_breakers[profile] = CircuitBreaker()

        breaker = self.circuit_breakers[profile]

        # Check circuit breaker
        if not breaker.should_attempt_reconnect():
            raise CircuitBreakerOpenError(f"{profile} circuit is OPEN")

        try:
            # Try to establish connection
            connection = await self._establish_connection(profile, port)
            breaker.record_success()

            # Store connection
            self.connections[profile] = connection

            if self._on_connection_restored:
                self._on_connection_restored(profile, connection)

            return connection

        except Exception as e:
            breaker.record_failure()
            print(f"[CDPConnectionManager] Connection failed for {profile}: {e}")
            raise

    async def _establish_connection(self, profile: str, port: int) -> CDPConnection:
        """Establish CDP connection to Chrome"""
        # Reuse playwright instance if available
        if profile not in self.playwright_instances:
            self.playwright_instances[profile] = await async_playwright().start()

        playwright = self.playwright_instances[profile]

        # Connect to existing Chrome via CDP
        browser = await playwright.chromium.connect_over_cdp(
            f"http://127.0.0.1:{port}"
        )

        # Get default context (existing Chrome session)
        contexts = browser.contexts
        if not contexts:
            raise Exception(f"No contexts found for {profile}")

        context = contexts[0]

        # Get Teams page
        pages = context.pages
        teams_page = None
        for page in pages:
            if "teams.microsoft.com" in page.url:
                teams_page = page
                break

        if not teams_page:
            # No Teams page yet, wait or use first page
            teams_page = pages[0] if pages else await context.new_page()

        return CDPConnection(
            profile=profile,
            port=port,
            browser=browser,
            context=context,
            page=teams_page,
            connected=True,
            last_ping=datetime.now()
        )

    async def reconnect(self, profile: str) -> bool:
        """Attempt to reconnect a lost connection"""
        connection = self.connections.get(profile)
        if not connection:
            print(f"[CDPConnectionManager] No connection record for {profile}")
            return False

        print(f"[CDPConnectionManager] Attempting reconnect for {profile}...")

        try:
            # Try to reconnect
            new_connection = await self.connect(profile, connection.port)
            print(f"[CDPConnectionManager] Reconnected {profile}")
            return True

        except CircuitBreakerOpenError:
            print(f"[CDPConnectionManager] Circuit breaker OPEN for {profile}, waiting...")
            return False

        except Exception as e:
            print(f"[CDPConnectionManager] Reconnect failed for {profile}: {e}")
            return False

    async def disconnect(self, profile: str):
        """Disconnect and cleanup"""
        connection = self.connections.get(profile)
        if not connection:
            return

        try:
            if connection.browser:
                await connection.browser.close()
            connection.connected = False
        except Exception as e:
            print(f"[CDPConnectionManager] Error disconnecting {profile}: {e}")

        # Keep playwright instance for reuse
        # Only clean it up on shutdown

    async def start_health_monitoring(self):
        """Start background health check loop"""
        self.is_running = True
        self._health_check_task = asyncio.create_task(self._health_check_loop())

    async def stop_health_monitoring(self):
        """Stop health monitoring"""
        self.is_running = False
        if self._health_check_task:
            self._health_check_task.cancel()
            try:
                await self._health_check_task
            except asyncio.CancelledError:
                pass

    async def _health_check_loop(self):
        """Active health monitoring via CDP"""
        while self.is_running:
            for profile, connection in list(self.connections.items()):
                if not connection.connected:
                    continue

                # Ping check
                is_healthy = await self._ping_connection(connection)

                if not is_healthy:
                    print(f"[CDPConnectionManager] {profile} unresponsive")
                    connection.connected = False

                    if self._on_connection_lost:
                        self._on_connection_lost(profile)

                    # Try to reconnect
                    asyncio.create_task(self.reconnect(profile))

            await asyncio.sleep(self.health_check_interval)

    async def _ping_connection(self, connection: CDPConnection) -> bool:
        """Ping connection to check if alive"""
        if not connection.page:
            return False

        try:
            # Simple evaluation to test connection
            await asyncio.wait_for(
                connection.page.evaluate("1 + 1"),
                timeout=self.ping_timeout
            )
            connection.last_ping = datetime.now()
            return True

        except asyncio.TimeoutError:
            return False

        except Exception:
            return False

    def get_connection(self, profile: str) -> Optional[CDPConnection]:
        """Get connection for profile"""
        return self.connections.get(profile)

    async def cleanup(self):
        """Cleanup all connections and playwright instances"""
        # Close all connections
        for profile in list(self.connections.keys()):
            await self.disconnect(profile)

        # Stop playwright instances
        for profile, playwright in self.playwright_instances.items():
            try:
                await playwright.stop()
            except Exception as e:
                print(f"[CDPConnectionManager] Error stopping playwright for {profile}: {e}")

        self.playwright_instances.clear()
        self.connections.clear()


# Example usage
async def main():
    manager = CDPConnectionManager()

    try:
        # Connect to ECS Teams
        conn_ecs = await manager.connect("ECS", 9222)
        print(f"Connected to ECS: {conn_ecs.page.url}")

        # Connect to Workspace Teams
        conn_Workspace = await manager.connect("Workspace", 9222)
        print(f"Connected to Workspace: {conn_Workspace.page.url}")

        # Start health monitoring
        await manager.start_health_monitoring()

        # Keep running
        print("Health monitoring active. Press Ctrl+C to stop.")
        await asyncio.Event().wait()

    except CircuitBreakerOpenError as e:
        print(f"Circuit breaker open: {e}")

    except KeyboardInterrupt:
        print("\nShutting down...")

    finally:
        await manager.stop_health_monitoring()
        await manager.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
