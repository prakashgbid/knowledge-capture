"""
PKA Dashboard Server

Main server that integrates WebSocket streaming, REST API, and metrics collection
for the PKA Dashboard.
"""

import asyncio
import logging
from typing import Optional
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
import uvicorn

from src.dashboard.websocket.websocket_manager import get_websocket_manager
from src.dashboard.api.dashboard_api import router as dashboard_router
from src.metrics.collectors.system_monitor import SystemMonitor

logger = logging.getLogger(__name__)


class DashboardServer:
    """
    PKA Dashboard Server

    Integrates:
    - WebSocket manager for real-time updates
    - REST API for data queries
    - System metrics collection
    - Static file serving for React frontend
    """

    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = 8080,
        ws_port: int = 8765
    ):
        """
        Initialize dashboard server.

        Args:
            host: Host to bind HTTP server to
            port: Port for HTTP/REST API server
            ws_port: Port for WebSocket server
        """
        self.host = host
        self.port = port
        self.ws_port = ws_port

        # FastAPI app
        self.app = FastAPI(
            title="PKA Dashboard API",
            description="Real-time dashboard for PKA system monitoring and analytics",
            version="1.0.0"
        )

        # Configure CORS (adjust for production)
        self.app.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],  # Configure appropriately for production
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

        # Include API routers
        self.app.include_router(dashboard_router)

        # Mount static files (React frontend) - serve from /static for assets
        import os
        from pathlib import Path
        from fastapi.responses import FileResponse

        static_dir = os.path.join(
            os.path.dirname(__file__),
            "web/dist"
        )
        if os.path.exists(static_dir):
            # Mount assets directory for JS/CSS files
            assets_dir = os.path.join(static_dir, "assets")
            if os.path.exists(assets_dir):
                self.app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

            # Serve index.html for root and SPA routes
            index_path = os.path.join(static_dir, "index.html")

            @self.app.get("/")
            async def serve_root():
                return FileResponse(index_path)

            @self.app.get("/{full_path:path}")
            async def serve_spa(full_path: str):
                """Serve index.html for all non-API, non-asset routes (SPA routing)"""
                # Don't intercept API routes
                if full_path.startswith("api/") or full_path.startswith("docs") or full_path.startswith("openapi.json"):
                    return {"detail": "Not Found"}

                # Check if file exists in static dir (for other static files like favicon)
                file_path = os.path.join(static_dir, full_path)
                if os.path.exists(file_path) and os.path.isfile(file_path):
                    return FileResponse(file_path)

                # Otherwise serve index.html (SPA routing)
                return FileResponse(index_path)

            logger.info(f"Mounted static files from {static_dir}")
        else:
            logger.warning(f"Static directory not found: {static_dir}")

        # Components
        self.websocket_manager = get_websocket_manager()
        self.system_monitor = SystemMonitor(update_interval=1.0)

        # Server task
        self.server_task: Optional[asyncio.Task] = None
        self.running = False

        logger.info(f"Dashboard Server initialized (HTTP: {port}, WS: {ws_port})")

    async def _system_metrics_callback(self, metrics: dict):
        """Callback for system metrics - broadcast via WebSocket"""
        await self.websocket_manager.broadcast_system_update(metrics)

    async def start(self):
        """Start the dashboard server"""
        if self.running:
            logger.warning("Dashboard server already running")
            return

        self.running = True

        try:
            # Start WebSocket server
            logger.info("Starting WebSocket server...")
            await self.websocket_manager.start(
                host=self.host,
                port=self.ws_port
            )

            # Start system monitoring
            logger.info("Starting system metrics collection...")
            await self.system_monitor.start(self._system_metrics_callback)

            # Start HTTP/REST API server
            logger.info(f"Starting HTTP server on {self.host}:{self.port}...")
            config = uvicorn.Config(
                app=self.app,
                host=self.host,
                port=self.port,
                log_level="info"
            )
            server = uvicorn.Server(config)
            self.server_task = asyncio.create_task(server.serve())

            logger.info("="*60)
            logger.info("PKA Dashboard Server Started Successfully")
            logger.info(f"  REST API:   http://{self.host}:{self.port}")
            logger.info(f"  WebSocket:  ws://{self.host}:{self.ws_port}")
            logger.info(f"  API Docs:   http://{self.host}:{self.port}/docs")
            logger.info("="*60)

            # Wait for server task
            await self.server_task

        except Exception as e:
            logger.error(f"Error starting dashboard server: {e}")
            await self.stop()
            raise

    async def stop(self):
        """Stop the dashboard server"""
        if not self.running:
            return

        logger.info("Stopping dashboard server...")
        self.running = False

        # Stop system monitoring
        await self.system_monitor.stop()

        # Stop WebSocket server
        await self.websocket_manager.stop()

        # Stop HTTP server
        if self.server_task:
            self.server_task.cancel()
            try:
                await self.server_task
            except asyncio.CancelledError:
                pass

        logger.info("Dashboard server stopped")

    def get_client_count(self) -> int:
        """Get number of connected WebSocket clients"""
        return self.websocket_manager.get_client_count()


# Standalone execution for testing
async def main():
    """Main function for standalone testing"""
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )

    server = DashboardServer(
        host="0.0.0.0",
        port=8080,
        ws_port=8765
    )

    try:
        await server.start()
    except KeyboardInterrupt:
        logger.info("Received interrupt signal")
    finally:
        await server.stop()


if __name__ == "__main__":
    asyncio.run(main())
