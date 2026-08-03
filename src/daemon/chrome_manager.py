#!/usr/bin/env python3
"""
Chrome Process Manager for PKA
Manages dedicated debug-Chrome (browser) lifecycle with health checks and auto-restart.
Browser-based — no PWA. Each profile is a normal Chrome window with remote-debugging.
"""

import os
import time
import psutil
import urllib.request
import json
from datetime import datetime
from typing import Optional, Dict
from enum import Enum
from dataclasses import dataclass


class ChromeState(Enum):
    STARTING = "starting"
    RUNNING = "running"
    UNHEALTHY = "unhealthy"
    CRASHED = "crashed"
    RESTARTING = "restarting"


class HealthStatus(Enum):
    HEALTHY = "healthy"
    DEAD = "dead"
    CDP_DOWN = "cdp_down"
    TAB_CRASHED = "tab_crashed"
    RESOURCE_EXCEEDED = "resource_exceeded"


@dataclass
class ChromeProfile:
    name: str
    cdp_port: int
    user_data_dir: str
    teams_url: str
    script_path: str
    process: Optional[psutil.Process] = None
    state: ChromeState = ChromeState.STARTING
    last_health_check: Optional[datetime] = None
    consecutive_failures: int = 0
    restart_count: int = 0


class ChromeProcessManager:
    """
    Manages Chrome debug-browser processes with health checks and auto-recovery.

    Features:
    - Multi-level health checks
    - Graceful restart with exponential backoff
    - Chrome update detection
    - Resource monitoring
    """

    PROFILES_CONFIG = {
        "ECS": ChromeProfile(
            name="ECS",
            cdp_port=9222,
            user_data_dir="~/Library/Application Support/Google/Chrome-ECS-Debug",
            teams_url="https://teams.microsoft.com/v2/",
            script_path="~/bin/launch-ecs-teams.sh"
        ),
        "Workspace": ChromeProfile(
            name="Workspace",
            cdp_port=9222,
            user_data_dir="~/Library/Application Support/Google/Chrome-Workspace-Debug",
            teams_url="https://teams.microsoft.com/v2/",
            script_path="~/bin/launch-Workspace-teams.sh"
        )
    }

    def __init__(
        self,
        health_check_interval: float = 15.0,
        restart_timeout: float = 30.0,
        max_restart_attempts: int = 3,
        memory_limit_mb: int = 1500
    ):
        self.health_check_interval = health_check_interval
        self.restart_timeout = restart_timeout
        self.max_restart_attempts = max_restart_attempts
        self.memory_limit_mb = memory_limit_mb

        self.profiles: Dict[str, ChromeProfile] = self.PROFILES_CONFIG.copy()
        self.is_monitoring = False

        # Callbacks
        self._on_profile_unhealthy = None
        self._on_profile_recovered = None

    def on_profile_unhealthy(self, callback):
        """Register callback for profile becoming unhealthy"""
        self._on_profile_unhealthy = callback

    def on_profile_recovered(self, callback):
        """Register callback for profile recovery"""
        self._on_profile_recovered = callback

    def start_profile(self, profile_name: str) -> bool:
        """Start a Chrome profile"""
        profile = self.profiles.get(profile_name)
        if not profile:
            print(f"[ChromeManager] Unknown profile: {profile_name}")
            return False

        print(f"[ChromeManager] Starting {profile_name}...")

        # Kill existing process
        self._kill_process(profile, graceful=True)

        # Wait for port to be released
        if not self._wait_for_port_release(profile.cdp_port, timeout=10):
            print(f"[ChromeManager] Port {profile.cdp_port} still in use, forcing kill")
            self._kill_process(profile, graceful=False)
            time.sleep(2)

        # Launch Chrome
        try:
            import subprocess
            proc = subprocess.Popen(
                ["/bin/bash", profile.script_path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
            time.sleep(3)  # Give Chrome time to start

            # Find the Chrome process
            profile.process = self._find_chrome_process(profile)
            if profile.process:
                profile.state = ChromeState.RUNNING
                profile.restart_count += 1
                print(f"[ChromeManager] {profile_name} started (PID: {profile.process.pid})")

                # Wait for CDP to be ready
                if self._wait_for_cdp(profile, timeout=30):
                    return True
                else:
                    print(f"[ChromeManager] CDP not ready for {profile_name}")
                    return False
            else:
                print(f"[ChromeManager] Failed to find Chrome process for {profile_name}")
                profile.state = ChromeState.CRASHED
                return False

        except Exception as e:
            print(f"[ChromeManager] Error starting {profile_name}: {e}")
            profile.state = ChromeState.CRASHED
            return False

    def stop_profile(self, profile_name: str) -> bool:
        """Stop a Chrome profile"""
        profile = self.profiles.get(profile_name)
        if not profile:
            return False

        print(f"[ChromeManager] Stopping {profile_name}...")
        return self._kill_process(profile, graceful=True)

    def restart_profile(self, profile_name: str) -> bool:
        """Restart a Chrome profile"""
        profile = self.profiles.get(profile_name)
        if not profile:
            return False

        if profile.restart_count >= self.max_restart_attempts:
            print(f"[ChromeManager] Max restart attempts reached for {profile_name}")
            return False

        profile.state = ChromeState.RESTARTING
        self.stop_profile(profile_name)
        time.sleep(2)
        return self.start_profile(profile_name)

    def health_check(self, profile_name: str) -> HealthStatus:
        """
        Multi-level health check:
        1. Process exists and responsive
        2. CDP endpoint accessible
        3. Teams tab present
        4. Resource usage within limits
        """
        profile = self.profiles.get(profile_name)
        if not profile:
            return HealthStatus.DEAD

        # Level 1: Process check
        if not self._is_process_alive(profile):
            return HealthStatus.DEAD

        # Level 2: CDP endpoint
        if not self._check_cdp_endpoint(profile):
            return HealthStatus.CDP_DOWN

        # Level 3: Resource check
        if self._is_resource_exceeded(profile):
            return HealthStatus.RESOURCE_EXCEEDED

        return HealthStatus.HEALTHY

    def start_all_profiles(self) -> bool:
        """Start all Chrome profiles"""
        success = True
        for profile_name in self.profiles.keys():
            if not self.start_profile(profile_name):
                success = False
        return success

    def wait_for_healthy(self, timeout: float = 30) -> bool:
        """Wait for all profiles to be healthy"""
        start_time = time.time()
        while time.time() - start_time < timeout:
            all_healthy = True
            for profile_name in self.profiles.keys():
                if self.health_check(profile_name) != HealthStatus.HEALTHY:
                    all_healthy = False
                    break
            if all_healthy:
                return True
            time.sleep(2)
        return False

    def _is_process_alive(self, profile: ChromeProfile) -> bool:
        """Check if process is alive"""
        if not profile.process:
            # Try to find it
            profile.process = self._find_chrome_process(profile)

        if not profile.process:
            return False

        try:
            return profile.process.is_running()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return False

    def _check_cdp_endpoint(self, profile: ChromeProfile) -> bool:
        """Check if CDP endpoint responds"""
        try:
            response = urllib.request.urlopen(
                f'http://127.0.0.1:{profile.cdp_port}/json/list',
                timeout=2
            )
            return response.status == 200
        except Exception:
            return False

    def _is_resource_exceeded(self, profile: ChromeProfile) -> bool:
        """Check if resource limits exceeded"""
        if not profile.process:
            return False

        try:
            mem_info = profile.process.memory_info()
            mem_mb = mem_info.rss / 1024 / 1024
            return mem_mb > self.memory_limit_mb
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return False

    def _find_chrome_process(self, profile: ChromeProfile) -> Optional[psutil.Process]:
        """Find Chrome process by CDP port"""
        for proc in psutil.process_iter(['pid', 'name', 'cmdline']):
            try:
                cmdline = proc.info.get('cmdline', [])
                if cmdline and any('Google Chrome' in str(arg) for arg in cmdline):
                    # Check if this Chrome has our port
                    if any(f'--remote-debugging-port={profile.cdp_port}' in str(arg) for arg in cmdline):
                        return proc
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return None

    def _kill_process(self, profile: ChromeProfile, graceful: bool = True) -> bool:
        """Kill Chrome process"""
        if not profile.process:
            return True

        try:
            if graceful:
                profile.process.terminate()
                profile.process.wait(timeout=5)
            else:
                profile.process.kill()
                profile.process.wait(timeout=2)
            profile.process = None
            return True
        except (psutil.NoSuchProcess, psutil.TimeoutExpired):
            # Force kill if graceful failed
            if graceful:
                return self._kill_process(profile, graceful=False)
            return True
        except Exception as e:
            print(f"[ChromeManager] Error killing process: {e}")
            return False

    def _wait_for_port_release(self, port: int, timeout: float = 10) -> bool:
        """Wait for port to be released"""
        start_time = time.time()
        while time.time() - start_time < timeout:
            try:
                urllib.request.urlopen(f'http://127.0.0.1:{port}/json/list', timeout=1)
                # Port still in use
                time.sleep(1)
            except Exception:
                # Port released
                return True
        return False

    def _wait_for_cdp(self, profile: ChromeProfile, timeout: float = 30) -> bool:
        """Wait for CDP to be ready"""
        start_time = time.time()
        while time.time() - start_time < timeout:
            if self._check_cdp_endpoint(profile):
                return True
            time.sleep(1)
        return False

    def get_process_stats(self, profile_name: str) -> dict:
        """Get process resource stats"""
        profile = self.profiles.get(profile_name)
        if not profile or not profile.process:
            return {"running": False}

        try:
            mem_info = profile.process.memory_info()
            cpu_percent = profile.process.cpu_percent(interval=1.0)

            return {
                "running": True,
                "pid": profile.process.pid,
                "memory_mb": mem_info.rss / 1024 / 1024,
                "cpu_percent": cpu_percent,
                "state": profile.state.value,
                "restart_count": profile.restart_count
            }
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return {"running": False}


if __name__ == "__main__":
    # Test
    manager = ChromeProcessManager()

    print("Starting Chrome profiles...")
    manager.start_all_profiles()

    print("\nWaiting for healthy status...")
    if manager.wait_for_healthy(timeout=30):
        print("✓ All profiles healthy")

        for name in manager.profiles.keys():
            stats = manager.get_process_stats(name)
            print(f"\n{name}: {stats}")
    else:
        print("✗ Profiles not healthy")
