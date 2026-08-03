#!/usr/bin/env python3
"""
Main Orchestrator for PKA - Maximum-Scale Local AI Chief of Staff
Integrates all components into a unified system
"""

import asyncio
from pathlib import Path

# Phase 1: Monitoring Infrastructure
from daemon.chrome_manager import ChromeProcessManager
from browser.cdp_connection_manager import CDPConnectionManager

# Phase 2: AI Agents
from ai.task_scheduler import AITaskScheduler
from agents.orchestrator_agent import OrchestratorAgent
from agents.meeting_agent import MeetingAgent
from agents.email_agent import EmailAgent
from agents.priority_agent import PriorityAgent
from agents.code_agent import CodeAgent
from agents.writing_agent import WritingAgent
from agents.memory_agent import MemoryAgent
from agents.tool_agent import ToolAgent
from agents.vision_agent import VisionAgent

# Phase 3: Data Collection
from collectors.collector_manager import CollectorManager
from collectors.teams_chat_collector import TeamsChatCollector
from collectors.outlook_collector import OutlookCollector
from collectors.calendar_collector import CalendarCollector
from collectors.filesystem_monitor import FileSystemMonitor

# Knowledge & Learning
from knowledge.graph_builder import KnowledgeGraph
from knowledge.entity_extractor import EntityExtractor
from storage.sources_db import SourcesDB
from learning.feedback_loop import FeedbackDatabase, LearningEngine

# Workflows
from workflows.autonomous_workflows import AutonomousWorkflows


class PKAOrchestrator:
    """
    Main orchestrator for the entire PKA system.

    Integrates:
    - 24/7 monitoring (Chrome, CDP)
    - 9 AI agents (Orchestrator + 8 specialists)
    - 5 data collectors (Teams, Outlook, Calendar, FileSystem, Manager)
    - Knowledge graph + vector search
    - Autonomous workflows
    - Continuous learning
    """

    def __init__(self, config_path: str = "config/daemon.yaml"):
        self.config_path = config_path
        self.is_running = False

        # === PHASE 1: Monitoring ===
        self.chrome_manager = None
        self.cdp_manager = None

        # === PHASE 2: AI System ===
        self.ai_scheduler = None
        self.orchestrator = None
        self.agents = {}

        # === PHASE 3: Data Collection ===
        self.collector_manager = None
        self.sources_db = None
        self.knowledge_graph = None
        self.entity_extractor = None

        # === PHASE 4: Learning ===
        self.feedback_db = None
        self.learning_engine = None

        # === PHASE 5: Workflows ===
        self.workflows = None

    async def initialize(self):
        """Initialize all components"""
        print("=== PKA INITIALIZATION ===")

        # === PHASE 1: Monitoring Infrastructure ===
        print("\n[1/5] Initializing monitoring infrastructure...")
        await self._init_monitoring()

        # === PHASE 2: AI Agents ===
        print("\n[2/5] Initializing AI agents...")
        await self._init_ai_agents()

        # === PHASE 3: Data Collection ===
        print("\n[3/5] Initializing data collectors...")
        await self._init_collectors()

        # === PHASE 4: Knowledge & Learning ===
        print("\n[4/5] Initializing knowledge systems...")
        await self._init_knowledge_systems()

        # === PHASE 5: Autonomous Workflows ===
        print("\n[5/5] Initializing autonomous workflows...")
        await self._init_workflows()

        print("\n✅ PKA INITIALIZATION COMPLETE")

    async def _init_monitoring(self):
        """Initialize Chrome and CDP monitoring"""
        # Chrome Process Manager
        self.chrome_manager = ChromeProcessManager(
            health_check_interval=15.0,
            restart_timeout=30.0,
            max_restart_attempts=3
        )

        # Register Chrome profiles
        self.chrome_manager.register_profile(
            name="Workspace",
            port=9222,
            script_path="~/bin/launch-Workspace-teams.sh"
        )

        # Start Chrome profiles
        self.chrome_manager.start_profile("Workspace")
        print("  ✓ Chrome Process Manager started")

        # CDP Connection Manager
        self.cdp_manager = CDPConnectionManager(
            health_check_interval=5.0,
            ping_timeout=5.0
        )
        print("  ✓ CDP Connection Manager initialized")

    async def _init_ai_agents(self):
        """Initialize AI task scheduler and all agents"""
        # AI Task Scheduler
        self.ai_scheduler = AITaskScheduler(
            max_concurrent_tasks=2,
            max_concurrent_per_model=1
        )
        self.ai_scheduler.start()
        print("  ✓ AI Task Scheduler started")

        # Initialize agents
        self.agents = {
            "orchestrator": OrchestratorAgent(self.ai_scheduler),
            "meeting": MeetingAgent(self.ai_scheduler),
            "email": EmailAgent(self.ai_scheduler),
            "priority": PriorityAgent(self.ai_scheduler),
            "code": CodeAgent(self.ai_scheduler),
            "writing": WritingAgent(self.ai_scheduler),
            "memory": MemoryAgent(),
            "tool": ToolAgent(self.ai_scheduler),
            "vision": VisionAgent(self.ai_scheduler)
        }

        print(f"  ✓ Initialized {len(self.agents)} AI agents")

    async def _init_collectors(self):
        """Initialize data collectors"""
        # Sources database
        self.sources_db = SourcesDB("data/sources.db")
        print("  ✓ Sources database initialized")

        # Collector Manager
        self.collector_manager = CollectorManager()

        # Register collectors
        collectors = [
            TeamsChatCollector(cdp_port=9222, poll_interval=2.0),
            OutlookCollector(cdp_port=9222, poll_interval=30.0),
            CalendarCollector(cdp_port=9222, poll_interval=60.0),
            FileSystemMonitor(poll_interval=5.0)
        ]

        for collector in collectors:
            self.collector_manager.register_collector(collector)

        # Set up item collected callback
        self.collector_manager.on_item_collected(self._on_item_collected)

        print(f"  ✓ Registered {len(collectors)} collectors")

    async def _init_knowledge_systems(self):
        """Initialize knowledge graph and learning"""
        # Knowledge Graph
        self.knowledge_graph = KnowledgeGraph()
        print("  ✓ Knowledge Graph initialized")

        # Entity Extractor
        self.entity_extractor = EntityExtractor(self.ai_scheduler)
        print("  ✓ Entity Extractor initialized")

        # Feedback & Learning
        self.feedback_db = FeedbackDatabase("data/feedback.db")
        self.learning_engine = LearningEngine(self.feedback_db)
        print("  ✓ Learning system initialized")

    async def _init_workflows(self):
        """Initialize autonomous workflows"""
        self.workflows = AutonomousWorkflows(
            memory_agent=self.agents["memory"],
            meeting_agent=self.agents["meeting"],
            email_agent=self.agents["email"],
            priority_agent=self.agents["priority"],
            code_agent=self.agents["code"],
            writing_agent=self.agents["writing"],
            tool_agent=self.agents["tool"]
        )

        workflow_names = self.workflows.engine.list_workflows()
        print(f"  ✓ Registered {len(workflow_names)} autonomous workflows:")
        for name in workflow_names:
            print(f"    - {name}")

    async def _on_item_collected(self, item):
        """Handle newly collected items"""
        # Store in sources DB
        if item.source == "teams_chat":
            self.sources_db.add_message(
                source=item.source,
                source_id=item.source_id,
                content_hash=item.content_hash,
                sender=item.data.get("sender", "Unknown"),
                text=item.data.get("text", ""),
                timestamp=item.timestamp
            )

        # Extract entities (async, non-blocking)
        asyncio.create_task(self._extract_and_populate_graph(item))

    async def _extract_and_populate_graph(self, item):
        """Extract entities and populate knowledge graph"""
        try:
            # Extract entities
            text = item.data.get("text", "")
            if not text or len(text) < 20:
                return

            extraction = await self.entity_extractor.extract(
                text=text,
                source_id=item.source_id
            )

            # Populate graph
            if extraction.graph_populated:
                # Already populated by extractor
                pass

        except Exception as e:
            print(f"[PKA] Entity extraction error: {e}")

    async def start(self):
        """Start the PKA system"""
        if self.is_running:
            print("PKA is already running")
            return

        print("\n=== STARTING PKA SYSTEM ===")
        self.is_running = True

        # Start collectors
        self.collector_manager.start_all()
        print("✓ Data collectors started")

        # Start autonomous monitoring
        # (workflows would be triggered by events)

        print("\n🚀 PKA SYSTEM RUNNING")
        print("=" * 50)

    async def stop(self):
        """Stop the PKA system"""
        if not self.is_running:
            return

        print("\n=== STOPPING PKA SYSTEM ===")
        self.is_running = False

        # Stop collectors
        await self.collector_manager.stop_all()
        print("✓ Data collectors stopped")

        # Stop AI scheduler
        if self.ai_scheduler:
            await self.ai_scheduler.stop()
            print("✓ AI scheduler stopped")

        # Close databases
        if self.sources_db:
            self.sources_db.close()
        if self.feedback_db:
            self.feedback_db.close()

        print("\n✅ PKA SYSTEM STOPPED")

    def get_status(self) -> dict:
        """Get system status"""
        return {
            "running": self.is_running,
            "chrome_profiles": len(self.chrome_manager.profiles) if self.chrome_manager else 0,
            "ai_agents": len(self.agents),
            "collectors": len(self.collector_manager.collectors) if self.collector_manager else 0,
            "workflows": len(self.workflows.engine.list_workflows()) if self.workflows else 0,
            "collector_status": self.collector_manager.get_status() if self.collector_manager else {},
            "ai_scheduler_stats": self.ai_scheduler.get_stats() if self.ai_scheduler else {}
        }


# Main entry point
async def main():
    """Run PKA system"""
    pka = PKAOrchestrator()

    try:
        # Initialize
        await pka.initialize()

        # Start
        await pka.start()

        # Print status
        print("\n=== SYSTEM STATUS ===")
        import json
        print(json.dumps(pka.get_status(), indent=2, default=str))

        # Run indefinitely (until Ctrl+C)
        print("\nPress Ctrl+C to stop...")
        while pka.is_running:
            await asyncio.sleep(60)

    except KeyboardInterrupt:
        print("\n\nReceived interrupt signal...")

    finally:
        await pka.stop()


if __name__ == "__main__":
    asyncio.run(main())
