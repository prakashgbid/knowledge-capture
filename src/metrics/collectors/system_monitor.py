"""
System Metrics Collector

Collects CPU, memory, disk, network, and uptime metrics every second
and streams them to the dashboard via WebSocket.
"""

import asyncio
import logging
import os
import psutil
from datetime import datetime, timedelta
from typing import Dict, Any, Optional
import time

# Local runtime data dir (never ~/Documents / OneDrive)
_DATA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
    "data",
)

logger = logging.getLogger(__name__)


class SystemMonitor:
    """
    Monitors system resources and streams metrics in real-time.

    Metrics Collected:
    - CPU usage (percent, per-core breakdown)
    - Memory usage (percent, GB, breakdown by process type)
    - Disk usage (percent, GB, I/O throughput)
    - Network activity (Mbps, packet counts)
    - Uptime (seconds, formatted string)
    - Process health (orchestrator, Chrome instances, Ollama)
    """

    def __init__(self, update_interval: float = 1.0):
        """
        Initialize system monitor.

        Args:
            update_interval: Seconds between metric updates (default: 1.0)
        """
        self.update_interval = update_interval
        self.running = False
        self.task: Optional[asyncio.Task] = None

        # Track start time for uptime calculation
        self.start_time = time.time()

        # Previous network I/O for rate calculation
        self.prev_net_io = None
        self.prev_net_time = None

        logger.info(f"System Monitor initialized (update interval: {update_interval}s)")

    def get_cpu_metrics(self) -> Dict[str, Any]:
        """Get CPU usage metrics"""
        try:
            # Overall CPU percent
            cpu_percent = psutil.cpu_percent(interval=0.1)

            # Per-core percentages
            per_core = psutil.cpu_percent(interval=0.1, percpu=True)

            # CPU frequencies (if available)
            try:
                freq = psutil.cpu_freq()
                cpu_freq = freq.current if freq else None
            except:
                cpu_freq = None

            return {
                'cpu_percent': round(cpu_percent, 1),
                'per_core': [round(c, 1) for c in per_core],
                'cpu_count': psutil.cpu_count(),
                'cpu_freq_mhz': round(cpu_freq, 0) if cpu_freq else None
            }
        except Exception as e:
            logger.error(f"Error collecting CPU metrics: {e}")
            return {'cpu_percent': 0, 'per_core': [], 'cpu_count': 0}

    def get_memory_metrics(self) -> Dict[str, Any]:
        """Get memory usage metrics"""
        try:
            # Virtual memory
            vm = psutil.virtual_memory()

            # Swap memory
            swap = psutil.swap_memory()

            # Memory breakdown by process type
            breakdown = self._get_memory_breakdown()

            return {
                'memory_percent': round(vm.percent, 1),
                'memory_used_gb': round(vm.used / (1024**3), 2),
                'memory_total_gb': round(vm.total / (1024**3), 2),
                'memory_available_gb': round(vm.available / (1024**3), 2),
                'swap_percent': round(swap.percent, 1),
                'swap_used_gb': round(swap.used / (1024**3), 2),
                'breakdown': breakdown
            }
        except Exception as e:
            logger.error(f"Error collecting memory metrics: {e}")
            return {'memory_percent': 0, 'memory_used_gb': 0, 'memory_total_gb': 0}

    def _get_memory_breakdown(self) -> Dict[str, float]:
        """Get memory usage breakdown by process type"""
        try:
            python_mem = 0
            chrome_mem = 0
            ollama_mem = 0
            other_mem = 0

            for proc in psutil.process_iter(['name', 'memory_info']):
                try:
                    mem_gb = proc.info['memory_info'].rss / (1024**3)
                    name = proc.info['name'].lower()

                    if 'python' in name:
                        python_mem += mem_gb
                    elif 'chrome' in name or 'google chrome' in name:
                        chrome_mem += mem_gb
                    elif 'ollama' in name:
                        ollama_mem += mem_gb
                    else:
                        other_mem += mem_gb
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue

            return {
                'python_gb': round(python_mem, 2),
                'chrome_gb': round(chrome_mem, 2),
                'ollama_gb': round(ollama_mem, 2),
                'other_gb': round(other_mem, 2)
            }
        except Exception as e:
            logger.error(f"Error getting memory breakdown: {e}")
            return {}

    def get_disk_metrics(self) -> Dict[str, Any]:
        """Get disk usage metrics"""
        try:
            # Disk usage for data directory (local runtime)
            data_path = _DATA_DIR
            try:
                disk_usage = psutil.disk_usage(data_path)
            except:
                # Fallback to root
                disk_usage = psutil.disk_usage('/')

            # Disk I/O
            disk_io = psutil.disk_io_counters()

            return {
                'disk_percent': round(disk_usage.percent, 1),
                'disk_used_gb': round(disk_usage.used / (1024**3), 1),
                'disk_total_gb': round(disk_usage.total / (1024**3), 1),
                'disk_free_gb': round(disk_usage.free / (1024**3), 1),
                'disk_read_mb': round(disk_io.read_bytes / (1024**2), 1) if disk_io else 0,
                'disk_write_mb': round(disk_io.write_bytes / (1024**2), 1) if disk_io else 0
            }
        except Exception as e:
            logger.error(f"Error collecting disk metrics: {e}")
            return {'disk_percent': 0, 'disk_used_gb': 0, 'disk_total_gb': 0}

    def get_network_metrics(self) -> Dict[str, Any]:
        """Get network activity metrics"""
        try:
            net_io = psutil.net_io_counters()
            current_time = time.time()

            # Calculate rates if we have previous data
            if self.prev_net_io and self.prev_net_time:
                time_delta = current_time - self.prev_net_time

                bytes_sent_delta = net_io.bytes_sent - self.prev_net_io.bytes_sent
                bytes_recv_delta = net_io.bytes_recv - self.prev_net_io.bytes_recv

                mbps_sent = (bytes_sent_delta / time_delta) / (1024**2)
                mbps_recv = (bytes_recv_delta / time_delta) / (1024**2)
            else:
                mbps_sent = 0
                mbps_recv = 0

            # Store for next iteration
            self.prev_net_io = net_io
            self.prev_net_time = current_time

            return {
                'network_mbps': round(mbps_sent + mbps_recv, 2),
                'network_sent_mbps': round(mbps_sent, 2),
                'network_recv_mbps': round(mbps_recv, 2),
                'packets_sent': net_io.packets_sent,
                'packets_recv': net_io.packets_recv,
                'errors': net_io.errin + net_io.errout,
                'drops': net_io.dropin + net_io.dropout
            }
        except Exception as e:
            logger.error(f"Error collecting network metrics: {e}")
            return {'network_mbps': 0}

    def get_uptime_metrics(self) -> Dict[str, Any]:
        """Get system uptime metrics"""
        try:
            uptime_seconds = int(time.time() - self.start_time)

            # Format uptime as "Xd Xh Xm"
            days = uptime_seconds // 86400
            hours = (uptime_seconds % 86400) // 3600
            minutes = (uptime_seconds % 3600) // 60

            if days > 0:
                uptime_formatted = f"{days}d {hours}h {minutes}m"
            elif hours > 0:
                uptime_formatted = f"{hours}h {minutes}m"
            else:
                uptime_formatted = f"{minutes}m"

            # Boot time
            boot_time = datetime.fromtimestamp(psutil.boot_time())

            return {
                'uptime_seconds': uptime_seconds,
                'uptime_formatted': uptime_formatted,
                'boot_time': boot_time.isoformat(),
                'current_time': datetime.now().isoformat()
            }
        except Exception as e:
            logger.error(f"Error collecting uptime metrics: {e}")
            return {'uptime_seconds': 0, 'uptime_formatted': '0m'}

    def get_process_health(self) -> Dict[str, Any]:
        """Get health status of key processes"""
        try:
            processes = {
                'orchestrator': self._find_process('main_orchestrator'),
                'chrome_ecs': self._find_process('chrome', port=9222),
                'chrome_Workspace': self._find_process('chrome', port=9222),
                'ollama': self._find_process('ollama')
            }

            return {name: bool(proc) for name, proc in processes.items()}
        except Exception as e:
            logger.error(f"Error checking process health: {e}")
            return {}

    def _find_process(self, name: str, port: Optional[int] = None) -> Optional[psutil.Process]:
        """Find process by name and optionally port"""
        try:
            for proc in psutil.process_iter(['name', 'cmdline', 'connections']):
                try:
                    proc_name = proc.info['name'].lower()

                    if name.lower() in proc_name or any(name.lower() in arg.lower() for arg in proc.info['cmdline'] or []):
                        # If port specified, check connections
                        if port:
                            connections = proc.info.get('connections', [])
                            if any(conn.laddr.port == port for conn in connections if hasattr(conn, 'laddr')):
                                return proc
                        else:
                            return proc
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
        except Exception as e:
            logger.error(f"Error finding process {name}: {e}")

        return None

    def collect_all_metrics(self) -> Dict[str, Any]:
        """Collect all system metrics"""
        return {
            **self.get_cpu_metrics(),
            **self.get_memory_metrics(),
            **self.get_disk_metrics(),
            **self.get_network_metrics(),
            **self.get_uptime_metrics(),
            'processes': self.get_process_health()
        }

    async def monitor_loop(self, callback):
        """
        Main monitoring loop that collects metrics and sends to callback.

        Args:
            callback: Async function to call with metrics (e.g., WebSocket broadcast)
        """
        logger.info("System monitor loop started")

        while self.running:
            try:
                # Collect metrics
                metrics = self.collect_all_metrics()

                # Send to callback
                await callback(metrics)

                # Wait for next interval
                await asyncio.sleep(self.update_interval)

            except asyncio.CancelledError:
                logger.info("System monitor loop cancelled")
                break
            except Exception as e:
                logger.error(f"Error in system monitor loop: {e}")
                await asyncio.sleep(self.update_interval)

    async def start(self, callback):
        """
        Start monitoring.

        Args:
            callback: Async function to call with metrics
        """
        if self.running:
            logger.warning("System monitor already running")
            return

        self.running = True
        self.task = asyncio.create_task(self.monitor_loop(callback))
        logger.info("System monitor started")

    async def stop(self):
        """Stop monitoring"""
        if not self.running:
            return

        self.running = False

        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass

        logger.info("System monitor stopped")
