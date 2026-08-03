"""
WebSocket Manager for Real-time Dashboard Updates

Handles bidirectional WebSocket communication for streaming metrics,
agent status, collector events, and insights to connected dashboard clients.
"""

import asyncio
import json
import logging
from typing import Dict, Set, Any, Optional
from datetime import datetime
import socketio
from aiohttp import web

logger = logging.getLogger(__name__)


class DashboardWebSocketManager:
    """
    Manages WebSocket connections and real-time event streaming to dashboard clients.

    Event Types:
    - system_update: System metrics (CPU, memory, disk, network)
    - agent_update: AI agent status and performance
    - collector_update: Data collector events
    - workflow_update: Workflow execution status
    - metric_update: Performance metrics
    - insight: New AI-generated insight
    - alert: System alert
    - pattern: Detected pattern (trend, anomaly, etc.)
    - prediction: Forecast update
    """

    def __init__(self):
        self.sio = socketio.AsyncServer(
            async_mode='aiohttp',
            cors_allowed_origins='*',  # Configure for production
            logger=logger,
            engineio_logger=logger
        )
        self.app = web.Application()
        self.sio.attach(self.app)

        # Connected clients
        self.clients: Set[str] = set()

        # Event handlers
        self._setup_handlers()

        # Background tasks
        self.background_tasks: Set[asyncio.Task] = set()
        self.running = False

        logger.info("Dashboard WebSocket Manager initialized")

    def _setup_handlers(self):
        """Setup WebSocket event handlers"""

        @self.sio.event
        async def connect(sid, environ):
            """Handle client connection"""
            self.clients.add(sid)
            logger.info(f"Dashboard client connected: {sid} (total: {len(self.clients)})")

            # Send initial state
            await self._send_initial_state(sid)

        @self.sio.event
        async def disconnect(sid):
            """Handle client disconnection"""
            self.clients.discard(sid)
            logger.info(f"Dashboard client disconnected: {sid} (remaining: {len(self.clients)})")

        @self.sio.event
        async def subscribe(sid, data):
            """Handle subscription to specific event types"""
            event_types = data.get('event_types', [])
            logger.info(f"Client {sid} subscribed to: {event_types}")
            # Could implement selective event routing here

        @self.sio.event
        async def request_data(sid, data):
            """Handle on-demand data requests"""
            data_type = data.get('type')
            logger.info(f"Client {sid} requested: {data_type}")

            if data_type == 'agents':
                await self._send_agent_status(sid)
            elif data_type == 'system':
                await self._send_system_metrics(sid)
            elif data_type == 'collectors':
                await self._send_collector_status(sid)

    async def _send_initial_state(self, sid: str):
        """Send initial dashboard state to newly connected client"""
        try:
            # Send system status
            await self.sio.emit('system_update', {
                'cpu': 0,
                'memory': 0,
                'disk': 0,
                'network': 0,
                'uptime': 0,
                'timestamp': datetime.now().isoformat()
            }, room=sid)

            # Send agent status
            await self.sio.emit('agents_status', {
                'agents': [],
                'timestamp': datetime.now().isoformat()
            }, room=sid)

            # Send collector status
            await self.sio.emit('collectors_status', {
                'collectors': [],
                'timestamp': datetime.now().isoformat()
            }, room=sid)

            logger.debug(f"Sent initial state to client {sid}")

        except Exception as e:
            logger.error(f"Error sending initial state to {sid}: {e}")

    async def _send_agent_status(self, sid: str):
        """Send current agent status"""
        # TODO: Get actual agent status from orchestrator
        pass

    async def _send_system_metrics(self, sid: str):
        """Send current system metrics"""
        # TODO: Get actual system metrics
        pass

    async def _send_collector_status(self, sid: str):
        """Send current collector status"""
        # TODO: Get actual collector status
        pass

    # Public API for broadcasting events

    async def broadcast_system_update(self, data: Dict[str, Any]):
        """
        Broadcast system metrics update to all clients.

        Args:
            data: System metrics (cpu, memory, disk, network, uptime)
        """
        if not self.clients:
            return

        event_data = {
            **data,
            'timestamp': datetime.now().isoformat()
        }

        await self.sio.emit('system_update', event_data)
        logger.debug(f"Broadcasted system_update to {len(self.clients)} clients")

    async def broadcast_agent_update(self, agent_name: str, data: Dict[str, Any]):
        """
        Broadcast agent status update.

        Args:
            agent_name: Name of the agent
            data: Agent status (status, task, progress, etc.)
        """
        if not self.clients:
            return

        event_data = {
            'agent': agent_name,
            **data,
            'timestamp': datetime.now().isoformat()
        }

        await self.sio.emit('agent_update', event_data)
        logger.debug(f"Broadcasted agent_update for {agent_name}")

    async def broadcast_collector_update(self, collector_name: str, data: Dict[str, Any]):
        """
        Broadcast collector event.

        Args:
            collector_name: Name of the collector
            data: Collector event data
        """
        if not self.clients:
            return

        event_data = {
            'collector': collector_name,
            **data,
            'timestamp': datetime.now().isoformat()
        }

        await self.sio.emit('collector_update', event_data)
        logger.debug(f"Broadcasted collector_update for {collector_name}")

    async def broadcast_workflow_update(self, workflow_name: str, data: Dict[str, Any]):
        """
        Broadcast workflow status update.

        Args:
            workflow_name: Name of the workflow
            data: Workflow status data
        """
        if not self.clients:
            return

        event_data = {
            'workflow': workflow_name,
            **data,
            'timestamp': datetime.now().isoformat()
        }

        await self.sio.emit('workflow_update', event_data)
        logger.debug(f"Broadcasted workflow_update for {workflow_name}")

    async def broadcast_metric_update(self, metric_name: str, value: Any):
        """
        Broadcast performance metric update.

        Args:
            metric_name: Name of the metric
            value: Metric value
        """
        if not self.clients:
            return

        event_data = {
            'metric': metric_name,
            'value': value,
            'timestamp': datetime.now().isoformat()
        }

        await self.sio.emit('metric_update', event_data)

    async def broadcast_alert(self, alert_data: Dict[str, Any]):
        """
        Broadcast system alert.

        Args:
            alert_data: Alert information (severity, category, message, recommendation)
        """
        if not self.clients:
            return

        event_data = {
            **alert_data,
            'timestamp': datetime.now().isoformat()
        }

        await self.sio.emit('alert', event_data)
        logger.warning(f"Broadcasted alert: {alert_data.get('severity')} - {alert_data.get('message')}")

    async def broadcast_insight(self, insight_data: Dict[str, Any]):
        """
        Broadcast AI-generated insight.

        Args:
            insight_data: Insight information (category, insight, recommendation, confidence)
        """
        if not self.clients:
            return

        event_data = {
            **insight_data,
            'timestamp': datetime.now().isoformat()
        }

        await self.sio.emit('insight', event_data)
        logger.info(f"Broadcasted insight: {insight_data.get('category')}")

    async def broadcast_pattern(self, pattern_data: Dict[str, Any]):
        """
        Broadcast detected pattern.

        Args:
            pattern_data: Pattern information (type, metric, details, insight)
        """
        if not self.clients:
            return

        event_data = {
            **pattern_data,
            'timestamp': datetime.now().isoformat()
        }

        await self.sio.emit('pattern', event_data)
        logger.info(f"Broadcasted pattern: {pattern_data.get('pattern_type')} in {pattern_data.get('metric')}")

    async def broadcast_prediction(self, prediction_data: Dict[str, Any]):
        """
        Broadcast forecast/prediction update.

        Args:
            prediction_data: Prediction information (metric, forecast, confidence)
        """
        if not self.clients:
            return

        event_data = {
            **prediction_data,
            'timestamp': datetime.now().isoformat()
        }

        await self.sio.emit('prediction', event_data)
        logger.info(f"Broadcasted prediction for {prediction_data.get('metric')}")

    # Status Monitoring Broadcasts

    async def broadcast_status_update(self, status_summary: Dict[str, Any]):
        """
        Broadcast system-wide status summary.

        Args:
            status_summary: Complete system status (integrations, collectors, storage, infrastructure)
        """
        if not self.clients:
            return

        event_data = {
            **status_summary,
            'timestamp': datetime.now().isoformat()
        }

        await self.sio.emit('status_update', event_data)
        logger.debug(f"Broadcasted status_update to {len(self.clients)} clients")

    async def broadcast_component_status(self, component: str, status: Dict[str, Any]):
        """
        Broadcast individual component status update.

        Args:
            component: Component name
            status: Component status data (status, response_time, error, etc.)
        """
        if not self.clients:
            return

        event_data = {
            'component': component,
            **status,
            'timestamp': datetime.now().isoformat()
        }

        await self.sio.emit('component_status', event_data)
        logger.debug(f"Broadcasted component_status for {component}")

    async def broadcast_pipeline_status(self, pipeline: str, status: Dict[str, Any]):
        """
        Broadcast pipeline status update.

        Args:
            pipeline: Pipeline name
            status: Pipeline metrics (stages, throughput, latency, bottleneck)
        """
        if not self.clients:
            return

        event_data = {
            'pipeline': pipeline,
            **status,
            'timestamp': datetime.now().isoformat()
        }

        await self.sio.emit('pipeline_status', event_data)
        logger.debug(f"Broadcasted pipeline_status for {pipeline}")

    # Lifecycle management

    async def start(self, host: str = '0.0.0.0', port: int = 8765):
        """
        Start WebSocket server.

        Args:
            host: Host to bind to
            port: Port to bind to
        """
        if self.running:
            logger.warning("WebSocket server already running")
            return

        self.running = True

        runner = web.AppRunner(self.app)
        await runner.setup()
        site = web.TCPSite(runner, host, port)
        await site.start()

        logger.info(f"Dashboard WebSocket server started on ws://{host}:{port}")

    async def stop(self):
        """Stop WebSocket server"""
        if not self.running:
            return

        self.running = False

        # Cancel background tasks
        for task in self.background_tasks:
            task.cancel()

        # Wait for tasks to complete
        if self.background_tasks:
            await asyncio.gather(*self.background_tasks, return_exceptions=True)

        self.background_tasks.clear()

        logger.info("Dashboard WebSocket server stopped")

    def get_client_count(self) -> int:
        """Get number of connected clients"""
        return len(self.clients)


# Global instance (singleton pattern)
_websocket_manager: Optional[DashboardWebSocketManager] = None


def get_websocket_manager() -> DashboardWebSocketManager:
    """Get or create global WebSocket manager instance"""
    global _websocket_manager
    if _websocket_manager is None:
        _websocket_manager = DashboardWebSocketManager()
    return _websocket_manager
