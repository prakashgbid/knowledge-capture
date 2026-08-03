#!/usr/bin/env /usr/bin/python3
"""
PKA Daemon Orchestrator for Personal Knowledge Assistant
Coordinates all components for automatic meeting capture and transcription
"""

import os
import sys
import signal
import threading
import time
import json
import yaml
from datetime import datetime
from pathlib import Path
from typing import Optional

# Force unbuffered output for logging
sys.stdout.reconfigure(line_buffering=True)
sys.stderr.reconfigure(line_buffering=True)

# Add parent to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from daemon.chrome_manager import ChromeProcessManager, HealthStatus
from storage.transcript_store import LiveTranscriptStore, clean_meeting_title
from knowledge.vectorstore import KnowledgeBase
from utils.active_hours import ActiveHours

# Optional: Browser-based caption monitor for speaker identification
try:
    from browser.teams_caption_monitor import TeamsCaptionMonitor, CaptionSegment
    from browser.cdp_connection_manager import CDPConnectionManager
    CAPTION_MONITOR_AVAILABLE = True
except ImportError:
    CAPTION_MONITOR_AVAILABLE = False
    print("[PKA Daemon] Caption monitor not available (install playwright)")

# Continuous Teams chat capture (priority #2).
# v2 = signal-driven beacon watcher (TeamsChatWatcher). v1 (TeamsChatSweeper) is
# kept importable for rollback until v2 is fully validated.
try:
    from collectors.teams_chat_watcher import TeamsChatWatcher
    CHAT_SWEEPER_AVAILABLE = True
except ImportError:
    CHAT_SWEEPER_AVAILABLE = False
    print("[PKA Daemon] Chat watcher not available (install playwright)")

# EM Teams chat sweeper — page-level CDP (Playwright hangs on EM's multi-tab
# browser). Separate worker from the Workspace WatcherV2.
try:
    from collectors.em_chat_sweeper import EMChatSweeper
    EM_SWEEPER_AVAILABLE = True
except Exception:
    EM_SWEEPER_AVAILABLE = False
    print("[PKA Daemon] EM chat sweeper not available")

# Outlook (Workspace) email sweeper — READ-ONLY Chrome-tab scrape of the Outlook tab
# on the Workspace browser (:9222). No API key for email; never clicks (would mark
# mail read). Separate worker.
try:
    from collectors.outlook_email_sweeper import OutlookEmailSweeper
    EMAIL_SWEEPER_AVAILABLE = True
except Exception:
    EMAIL_SWEEPER_AVAILABLE = False
    print("[PKA Daemon] Outlook email sweeper not available")

# For fuzzy text matching
from difflib import SequenceMatcher

# Configuration - use script location to determine base dir
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(os.path.dirname(_SCRIPT_DIR))  # Go up from src/daemon to root
LOG_DIR = os.path.join(BASE_DIR, "logs")
# Use /tmp for PID file to avoid OneDrive sync conflicts
PID_FILE = "/tmp/pka/daemon.pid"
CONFIG_FILE = os.path.join(BASE_DIR, "config", "daemon.yaml")


def load_config() -> dict:
    """Load configuration from daemon.yaml"""
    config = {}
    try:
        if os.path.exists(CONFIG_FILE):
            with open(CONFIG_FILE, 'r') as f:
                config = yaml.safe_load(f) or {}
            print(f"[PKA Daemon] Loaded config from {CONFIG_FILE}")
    except Exception as e:
        print(f"[PKA Daemon] Error loading config: {e}")
    return config


class PKADaemon:
    """
    Main daemon that orchestrates all PKA components.

    State Machine:
        IDLE -> CALL_DETECTED -> TRANSCRIBING -> CALL_ENDED -> IDLE

    Components:
        - TeamsCaptionMonitor: Reads Teams live captions via CDP/DOM (no audio)
        - Caption-driven meeting lifecycle (start on first caption, end on silence)
        - LiveTranscriptStore: Saves transcripts (no audio)
        - KnowledgeBase: Real-time indexing
    """

    def __init__(
        self,
        enable_speaker_id: bool = True,
        enable_caption_monitor: bool = True
    ):
        # Load configuration
        self.config = load_config()

        self.enable_speaker_id = enable_speaker_id
        self.enable_caption_monitor = enable_caption_monitor and CAPTION_MONITOR_AVAILABLE
        # Priority #2: continuous chat sweep (stands down during meetings)
        self.enable_chat_sweep = (
            self.config.get("chat_sweep", {}).get("enabled", True) and CHAT_SWEEPER_AVAILABLE
        )
        self.chat_sweeper = None
        self._chat_sweep_thread: Optional[threading.Thread] = None
        # EM chat sweeper (page-level CDP, separate worker)
        self.enable_em_sweep = (
            self.config.get("em_chat_sweep", {}).get("enabled", True) and EM_SWEEPER_AVAILABLE
        )
        self.em_chat_sweeper = None
        self._em_sweep_thread: Optional[threading.Thread] = None
        # Outlook email sweeper (read-only Chrome scrape, Workspace :9222)
        self.enable_email_sweep = (
            self.config.get("email_sweep", {}).get("enabled", True) and EMAIL_SWEEPER_AVAILABLE
        )
        self.email_sweeper = None
        self._email_sweep_thread: Optional[threading.Thread] = None

        # Audio fully retired - caption-only mode (Teams live captions via CDP/DOM)
        self.enable_audio_transcription = False

        # State
        self.state = "IDLE"
        self.is_running = False
        self.current_session: Optional[str] = None

        # Caption-driven meeting lifecycle (replaces the old audio detector):
        # - Session STARTS on first caption while IDLE (see _on_caption_received)
        # - Session ENDS when no caption arrives for `caption_silence_end_seconds`
        self._last_caption_ts: Optional[datetime] = None
        _td = self.config.get("teams_detection", {})
        self.caption_silence_end_seconds: float = float(
            _td.get("caption_silence_end_seconds", 120)
        )
        # Alarm earlier than end: a meeting is active but captions stopped flowing.
        self.caption_silence_alarm_seconds: float = float(
            _td.get("caption_silence_alarm_seconds", 45)
        )
        self._silence_alarm_fired: bool = False
        # Independent silent-miss guard state (call detected by signals but no captions).
        self._silent_call_since: Optional[datetime] = None
        self._silent_call_alarmed: bool = False
        self._end_watcher_thread: Optional[threading.Thread] = None

        # Components (lazy initialized)
        self.chrome_manager: Optional[ChromeProcessManager] = None
        self.cdp_manager: Optional[CDPConnectionManager] = None
        self.transcript_store: Optional[LiveTranscriptStore] = None
        self.knowledge_base: Optional[KnowledgeBase] = None

        # Caption monitor for speaker identification via Teams captions
        self.caption_monitor: Optional['TeamsCaptionMonitor'] = None

        # Recent captions buffer for speaker matching
        # Maps text (lowercase, normalized) -> (speaker, timestamp)
        self._recent_captions: dict = {}
        self._caption_lock = threading.Lock()

        # Ensure directories
        os.makedirs(LOG_DIR, exist_ok=True)

    def _init_components(self):
        """Initialize all components"""
        print("[PKA Daemon] Initializing components...")

        # Active-hours gate — all continuous monitoring (captions, chat sweep,
        # and future Outlook/Jira/Confluence pulls) runs ONLY inside this window
        # (default 08:00–20:00 ET). Outside it, watchers stand down.
        self.active_hours = ActiveHours.from_config(self.config)
        _ah = self.active_hours.describe()
        print(f"[PKA Daemon] Active hours: {_ah['window']} {_ah['timezone']} "
              f"(now {_ah['now_eastern']}, active={_ah['active_now']})")

        # PHASE 1: Chrome.
        # By DEFAULT the daemon does NOT manage/restart Chrome. The separate
        # `com.pka.chrome-watchdog` LaunchAgent keeps the Teams debug browsers alive;
        # the daemon only CONNECTS to them. Force-killing a running Chrome on every
        # daemon start (the old behaviour) left it un-attachable for Playwright
        # ("Browser context management is not supported") — observed live. Set
        # chrome_management.manage_chrome: true to re-enable in-daemon management.
        chrome_config = self.config.get("chrome_management", {})
        if chrome_config.get("manage_chrome", False):
            print("[PKA Daemon] Starting Chrome processes (in-daemon management)...")
            self.chrome_manager = ChromeProcessManager(
                health_check_interval=chrome_config.get("health_check_interval", 15.0),
                restart_timeout=chrome_config.get("restart_timeout", 30.0),
                max_restart_attempts=chrome_config.get("max_restart_attempts", 3),
                memory_limit_mb=chrome_config.get("memory_limit_mb", 1500)
            )
            self.chrome_manager.on_profile_unhealthy(self._handle_chrome_unhealthy)
            self.chrome_manager.on_profile_recovered(self._handle_chrome_recovered)
            if not self.chrome_manager.start_all_profiles():
                print("[PKA Daemon] Warning: Some Chrome profiles failed to start")
            if self.chrome_manager.wait_for_healthy(timeout=30):
                print("[PKA Daemon] ✓ Chrome profiles healthy")
            else:
                print("[PKA Daemon] ⚠ Chrome profiles not fully healthy - continuing anyway")
        else:
            self.chrome_manager = None
            print("[PKA Daemon] Chrome managed externally (chrome-watchdog); daemon connects only.")

        # PHASE 2: CDP Connection Management
        if CAPTION_MONITOR_AVAILABLE and self.enable_caption_monitor:
            cdp_config = self.config.get("cdp_connection", {})
            self.cdp_manager = CDPConnectionManager(
                health_check_interval=cdp_config.get("health_check_interval", 5.0),
                ping_timeout=cdp_config.get("ping_timeout", 5.0)
            )

            # Register CDP callbacks
            self.cdp_manager.on_connection_lost(self._handle_cdp_lost)
            self.cdp_manager.on_connection_restored(self._handle_cdp_restored)

            print("[PKA Daemon] ✓ CDP connection manager initialized")

        # PHASE 3: Meeting detection is caption-driven (audio detector retired).
        # The caption monitor reads Teams live captions via CDP/DOM; the first
        # caption starts a session and a caption-silence timeout ends it.
        print("[PKA Daemon] Meeting detection: caption-driven (audio fully retired)")

        # Caption monitor for speaker identification via Teams captions
        if self.enable_caption_monitor:
            print("[PKA Daemon] Initializing caption monitor...")
            self.caption_monitor = TeamsCaptionMonitor(config=self.config)
            self.caption_monitor.on_caption(self._on_caption_received)
            self.caption_monitor.on_connection_change(self._on_browser_connection_change)
            self.caption_monitor.start()
            print("[PKA Daemon] Caption monitor started (connects to Chrome via CDP)")

        # Priority #2: continuous chat capture — v2 signal-driven watcher.
        if self.enable_chat_sweep:
            cs_cfg = self.config.get("chat_sweep", {})
            self.chat_sweeper = TeamsChatWatcher(
                # Dedicated chat-sweep Chrome (own headless instance, port 9223) so
                # it never disturbs the visible daily browser on :9222.
                cdp_ports=cs_cfg.get("cdp_ports", [9223]),
                beacon_interval_seconds=float(cs_cfg.get("beacon_interval_seconds", 60)),
                safety_sweep_seconds=float(cs_cfg.get("safety_sweep_seconds", 1200)),
                max_capture_per_cycle=int(cs_cfg.get("max_capture_per_cycle", 60)),
                scroll_loads=int(cs_cfg.get("scroll_loads", 1)),
                # Stand down whenever a meeting is active (non-interference) OR
                # when outside active hours (8 AM–8 PM ET working window).
                # RCA 2026-06-09: chat/email capture used to FULLY stop during any
                # meeting (state==TRANSCRIBING). For a user in back-to-back meetings
                # this silently dropped hours of chats (e.g. evening USE-build asks).
                # Sweepers run on a dedicated page / separate browser and do NOT touch
                # the meeting tab, so they now keep running during meetings; they only
                # stand down outside active hours.
                is_busy=lambda: not self.active_hours.is_active(),
                on_alarm=self._raise_alarm,
                shadow=bool(cs_cfg.get("shadow", False)),
            )
            print("[PKA Daemon] Chat watcher v2 initialized (beacon-driven, stands down during meetings)")

        # EM Teams chat sweeper — page-level CDP, separate worker (Playwright hangs
        # on EM's multi-tab browser). Same stand-down gate; stores tagged tenant=EM.
        if self.enable_em_sweep:
            em_cfg = self.config.get("em_chat_sweep", {})
            self.em_chat_sweeper = EMChatSweeper(
                port=int(em_cfg.get("port", 9223)),
                beacon_interval_seconds=float(em_cfg.get("beacon_interval_seconds", 60)),
                # RCA 2026-06-09: chat/email capture used to FULLY stop during any
                # meeting (state==TRANSCRIBING). For a user in back-to-back meetings
                # this silently dropped hours of chats (e.g. evening USE-build asks).
                # Sweepers run on a dedicated page / separate browser and do NOT touch
                # the meeting tab, so they now keep running during meetings; they only
                # stand down outside active hours.
                is_busy=lambda: not self.active_hours.is_active(),
                on_alarm=self._raise_alarm,
                channel_targets=em_cfg.get("channels"),
                channel_every=int(em_cfg.get("channel_every", 8)),
            )
            print("[PKA Daemon] EM chat sweeper initialized (page-level CDP, port 9223)")

        # Outlook email sweeper — read-only scrape of the Workspace Outlook tab. Stands
        # down during meetings + off-hours (same gate). Stores tagged tenant=Workspace.
        if self.enable_email_sweep:
            em_mail_cfg = self.config.get("email_sweep", {})
            self.email_sweeper = OutlookEmailSweeper(
                port=int(em_mail_cfg.get("port", 9222)),
                beacon_interval_seconds=float(em_mail_cfg.get("beacon_interval_seconds", 90)),
                # RCA 2026-06-09: chat/email capture used to FULLY stop during any
                # meeting (state==TRANSCRIBING). For a user in back-to-back meetings
                # this silently dropped hours of chats (e.g. evening USE-build asks).
                # Sweepers run on a dedicated page / separate browser and do NOT touch
                # the meeting tab, so they now keep running during meetings; they only
                # stand down outside active hours.
                is_busy=lambda: not self.active_hours.is_active(),
                on_alarm=self._raise_alarm,
            )
            print("[PKA Daemon] Outlook email sweeper initialized (read-only, port 9222)")

        # Storage
        self.transcript_store = LiveTranscriptStore()

        # Knowledge base - DISABLED during live capture to prevent SQLite threading crashes
        # ChromaDB's SQLite backend is not thread-safe in async contexts
        # Transcripts are saved to JSON files and can be indexed in batch mode later
        self.knowledge_base = None  # KnowledgeBase() - DISABLED
        print("[PKA Daemon] Knowledge base disabled (prevents crashes)")

        print("[PKA Daemon] Components initialized")

    def _on_caption_received(self, segment: 'CaptionSegment'):
        """Handle caption received from Teams via browser"""
        # NOTE: meeting capture is EVENT-DRIVEN (only runs while a real meeting is
        # happening), so it adds no continuous load and must NOT be gated by
        # active-hours — otherwise after-hours calls are silently missed (observed
        # 2026-06-01, a 10 PM call). Active-hours applies only to the continuous
        # chat sweep, not to live meetings. Capture every meeting, any time.
        # Track caption arrival time for caption-silence meeting-end detection
        self._last_caption_ts = datetime.now()

        normalized_text = self._normalize_text(segment.text)

        with self._caption_lock:
            self._recent_captions[normalized_text] = {
                "speaker": segment.speaker,
                "timestamp": segment.timestamp,
                "profile": segment.profile,
                "original_text": segment.text
            }

            # Clean old captions (older than 30 seconds)
            now = datetime.now()
            to_remove = []
            for text, data in self._recent_captions.items():
                age = (now - data["timestamp"]).total_seconds()
                if age > 30:
                    to_remove.append(text)
            for text in to_remove:
                del self._recent_captions[text]

        # If audio transcription is disabled, handle captions as primary source
        if not self.enable_audio_transcription:
            # Auto-start session on first caption if not already in a session
            if self.state == "IDLE":
                print(f"[PKA Daemon] Caption-only mode: Auto-starting session from {segment.profile}")
                self._on_call_start(segment.timestamp)
                self._caption_count = 0
                self._last_checkpoint = datetime.now()

            # Save captions if we have an active session
            if self.current_session:
                self.transcript_store.add_segment(
                    text=segment.text,
                    speaker=segment.speaker,
                    timestamp=segment.timestamp,
                    confidence=0.95  # High confidence since it comes directly from Teams
                )
                # Keep the session title IN SYNC with the tab actually rendering
                # captions. The title must TRACK the live meeting, not just be
                # filled once — otherwise back-to-back meetings in one caption
                # session keep the FIRST meeting's (stale) title (long-standing
                # mislabel bug). Compare CLEAN titles so the volatile "(N)" unread
                # badge / "Calendar |" prefix don't cause churn; force-replace only
                # on a genuine meeting change.
                try:
                    sd = self.transcript_store.session_data
                    act = getattr(self.caption_monitor, "_active_caption_title", None) or {}
                    live_raw = next((x for x in act.values() if x), "")
                    if sd is not None and live_raw:
                        live_clean = clean_meeting_title(live_raw)
                        cur = sd.get("meeting_title") or ""
                        if live_clean and live_clean != cur:
                            self.transcript_store.set_meeting_title(live_raw, force=True)
                            if cur:
                                print(f"[PKA Daemon] Meeting title updated: '{cur}' -> '{live_clean}'")
                except Exception:
                    pass

                # Add to knowledge base (disabled by default to avoid SQLite
                # threading crashes — guard so a None KB doesn't kill the caption
                # callback, which is what dropped every live caption).
                if self.knowledge_base is not None:
                    self.knowledge_base.add_live_segment({
                        "text": segment.text,
                        "speaker": segment.speaker,
                        "time": segment.timestamp.isoformat()
                    })

                # Periodic checkpoint save (every 3 captions or 10 seconds - frequent due to Playwright crashes)
                self._caption_count += 1
                time_since_checkpoint = (datetime.now() - self._last_checkpoint).total_seconds()

                if self._caption_count >= 3 or time_since_checkpoint >= 10:
                    self.transcript_store.save_checkpoint()
                    self._caption_count = 0
                    self._last_checkpoint = datetime.now()
                    print(f"[TranscriptStore] Checkpoint saved (crash recovery)")

        # Log caption (optional - for debugging)
        print(f"[Caption:{segment.profile}] {segment.speaker}: {segment.text}")

    def _on_browser_connection_change(self, profile: str, connected: bool):
        """Handle browser connection status change"""
        status = "connected" if connected else "disconnected"
        print(f"[PKA Daemon] Chrome {profile} {status}")

    def _handle_chrome_unhealthy(self, profile_name: str):
        """Handle Chrome profile becoming unhealthy"""
        print(f"[PKA Daemon] ⚠ Chrome {profile_name} unhealthy - attempting recovery")

        # If in meeting, log data gap warning
        if self.state == "TRANSCRIBING":
            print(f"[PKA Daemon] ⚠ Caption data gap during meeting (Chrome {profile_name} down)")

        # Chrome manager will auto-restart, just log
        print(f"[PKA Daemon] Chrome manager will auto-restart {profile_name}")

    def _handle_chrome_recovered(self, profile_name: str):
        """Handle Chrome profile recovery"""
        print(f"[PKA Daemon] ✓ Chrome {profile_name} recovered")

        # If caption monitor exists, it should reconnect automatically via CDP manager
        if self.caption_monitor:
            print(f"[PKA Daemon] Caption monitor will reconnect to {profile_name}")

    def _handle_cdp_lost(self, profile: str):
        """Handle CDP connection lost"""
        print(f"[PKA Daemon] ⚠ CDP connection lost for {profile}")

        # If in meeting, log data gap
        if self.state == "TRANSCRIBING":
            print(f"[PKA Daemon] ⚠ Caption capture interrupted (CDP {profile} disconnected)")

    def _handle_cdp_restored(self, profile: str, connection):
        """Handle CDP connection restored"""
        print(f"[PKA Daemon] ✓ CDP connection restored for {profile}")

        # If in meeting, resume caption capture
        if self.state == "TRANSCRIBING":
            print(f"[PKA Daemon] ✓ Caption capture resumed ({profile})")

    def _normalize_text(self, text: str) -> str:
        """Normalize text for matching"""
        # Lowercase, remove extra spaces, basic punctuation normalization
        text = text.lower().strip()
        text = " ".join(text.split())  # Normalize whitespace
        # Remove common punctuation variations
        for char in ".,!?;:'\"":
            text = text.replace(char, "")
        return text

    def _on_call_start(self, start_time: datetime):
        """Handle Teams call start"""
        if self.state != "IDLE":
            print(f"[PKA Daemon] Ignoring call start - already in state: {self.state}")
            return

        self.state = "CALL_DETECTED"
        print(f"\n[PKA Daemon] ===== CALL DETECTED at {start_time.isoformat()} =====")

        # Generate session ID
        self.current_session = f"live_{start_time.strftime('%Y-%m-%d_%H-%M-%S')}"

        # Capture the meeting NAME from the live Teams tab title (contextual signal
        # so the transcript is "the <X> meeting", not just a date). The caption
        # monitor stores the last-probed signals incl. the tab title.
        meeting_title = ""
        try:
            # Prefer the title of the tab ACTUALLY rendering captions (the meeting
            # we're capturing) over a generic last-probed tab — fixes sessions
            # being named after a neighbouring meeting tab.
            act = getattr(self.caption_monitor, "_active_caption_title", None) or {}
            meeting_title = next((t for t in act.values() if t), "")
            if not meeting_title:
                sig = getattr(self.caption_monitor, "_last_signals", None) or {}
                meeting_title = sig.get("title", "") or ""
        except Exception:
            meeting_title = ""

        # Start transcript storage
        self.transcript_store.start_session(self.current_session, meeting_title=meeting_title)

        # Start knowledge base live session - DISABLED (prevents crashes)
        # self.knowledge_base.start_live_session(
        #     self.current_session,
        #     metadata={"date": start_time.strftime("%Y-%m-%d")}
        # )

        # Caption-only mode - no audio transcription needed
        self.state = "TRANSCRIBING"
        print(f"[PKA Daemon] Caption-only mode active for session: {self.current_session}")

    def _on_call_end(self, end_time: datetime, duration: float):
        """Handle Teams call end"""
        if self.state != "TRANSCRIBING":
            print(f"[PKA Daemon] Ignoring call end - in state: {self.state}")
            return

        self.state = "CALL_ENDED"
        print(f"\n[PKA Daemon] ===== CALL ENDED at {end_time.isoformat()} =====")
        print(f"[PKA Daemon] Duration: {duration:.1f}s")

        # End transcript storage
        transcript_path = self.transcript_store.end_session()

        # End knowledge base live session - DISABLED (prevents crashes)
        # kb_stats = self.knowledge_base.end_live_session()

        # Index the complete transcript - DISABLED (prevents crashes)
        # if transcript_path:
        #     try:
        #         self.knowledge_base.add_live_transcript(self.current_session)
        #     except Exception as e:
        #         print(f"[PKA Daemon] Error indexing transcript: {e}")

        # Run extraction (optional - can be done async)
        self._run_extraction()

        print(f"[PKA Daemon] Session complete: {self.current_session}")
        self.current_session = None
        self.state = "IDLE"

    def _run_extraction(self):
        """Run task/decision extraction on the completed transcript"""
        try:
            from llm.extractors import MeetingExtractor
            from tasks.task_store import TaskStore

            # Load transcript
            transcript = self.transcript_store.get_session(self.current_session)
            if not transcript:
                return

            full_text = transcript.get("full_text", "")
            if len(full_text) < 50:  # Skip very short transcripts
                return

            print(f"[PKA Daemon] Running extraction...")

            extractor = MeetingExtractor()

            # Extract tasks
            tasks = extractor.extract_tasks(full_text)
            print(f"[PKA Daemon] Found {len(tasks) if isinstance(tasks, list) else 0} tasks")

            # Import to task store
            if isinstance(tasks, list) and tasks:
                store = TaskStore()
                for task in tasks:
                    store.add_task(
                        session_id=self.current_session,
                        who=task.get("who", "Unknown"),
                        task=task.get("task", ""),
                        due=task.get("due", ""),
                        context=task.get("context", ""),
                        meeting_date=transcript.get("date")
                    )
                print(f"[PKA Daemon] Imported {len(tasks)} tasks")

        except Exception as e:
            print(f"[PKA Daemon] Extraction error: {e}")

    def start(self):
        """Start the daemon"""
        if self.is_running:
            print("[PKA Daemon] Already running")
            return

        print("[PKA Daemon] Starting...")

        # Single-instance lock: refuse to start if another live daemon is running.
        # Prevents multiple capture daemons fighting over the same Chrome tab/captions.
        existing = get_daemon_status()
        if existing.get("running") and existing.get("pid") != os.getpid():
            print(
                f"[PKA Daemon] Another daemon is already running (PID {existing['pid']}). "
                f"Refusing to start a second instance."
            )
            return

        # Initialize components
        self._init_components()

        # Write PID file (ensure its directory exists)
        os.makedirs(os.path.dirname(PID_FILE), exist_ok=True)
        with open(PID_FILE, "w") as f:
            f.write(str(os.getpid()))

        self.is_running = True
        self._silence_alarm_fired = False

        # Start caption-silence meeting-end watcher (replaces audio detector)
        self._end_watcher_thread = threading.Thread(
            target=self._meeting_end_watcher, daemon=True
        )
        self._end_watcher_thread.start()

        # Start the continuous chat sweeper in its own thread + event loop
        if self.chat_sweeper is not None:
            def _run_sweeper():
                import asyncio as _asyncio
                try:
                    _asyncio.run(self.chat_sweeper.run())
                except Exception as e:
                    print(f"[PKA Daemon] Chat sweeper crashed: {e}")
            self._chat_sweep_thread = threading.Thread(target=_run_sweeper, daemon=True)
            self._chat_sweep_thread.start()

        # Start the EM chat sweeper (page-level CDP, sync loop) in its own thread.
        if self.em_chat_sweeper is not None:
            def _run_em_sweeper():
                try:
                    self.em_chat_sweeper.run()
                except Exception as e:
                    print(f"[PKA Daemon] EM chat sweeper crashed: {e}")
            self._em_sweep_thread = threading.Thread(target=_run_em_sweeper, daemon=True)
            self._em_sweep_thread.start()

        # Start the Outlook email sweeper (read-only, sync loop) in its own thread.
        if self.email_sweeper is not None:
            def _run_email_sweeper():
                try:
                    self.email_sweeper.run()
                except Exception as e:
                    print(f"[PKA Daemon] Outlook email sweeper crashed: {e}")
            self._email_sweep_thread = threading.Thread(target=_run_email_sweeper, daemon=True)
            self._email_sweep_thread.start()
            print("[PKA Daemon] Chat sweeper running (priority #2)")

        print("[PKA Daemon] Running. Watching Teams captions for meetings...")
        print("[PKA Daemon] Press Ctrl+C to stop\n")

    def _meeting_live_in_dom(self):
        """Is a Teams call still present on the watched page? Returns True (call UI
        present), False (no call UI), or None (undetermined).

        IMPORTANT: this opens NO new CDP connection. It reads the in-meeting flag
        the caption monitor already refreshes on its OWN existing page connection.
        Adding a separate connection here would be a 3rd concurrent CDP client and
        can break capture (Chrome 149 'context management not supported')."""
        try:
            return self.caption_monitor.is_meeting_live()
        except Exception:
            return None

    def _meeting_end_watcher(self):
        """Detects meeting END and fires a genuine silent-failure alarm.

        End-detection is PRIMARILY via the live DOM (the call UI disappearing),
        which is prompt and accurate. Caption-silence is only a backstop:
        - after a brief caption pause, consult the DOM; if the call UI is gone the
          meeting truly ended -> end the session immediately (no false alarm);
        - only raise the "captions stopped" alarm if the DOM confirms we are STILL
          in the call but captions quit (a real failure);
        - as a backstop, end after `caption_silence_end_seconds` even if the DOM
          check was unavailable.
        """
        DOM_GRACE = 15  # seconds of caption pause before we bother consulting the DOM
        while self.is_running:
            try:
                # INDEPENDENT SILENT-MISS GUARD (the key robustness net): a call is
                # detected by the 5-signal probe (NON-caption signals included) but
                # captions never started flowing. A caption-only detector would miss
                # this entirely. The monitor auto-enables captions; here we ALARM if
                # it still isn't capturing — so a captions-off call can never be
                # silently un-captured.
                try:
                    live = self.caption_monitor.is_meeting_live() if self.caption_monitor else None
                    captioning = self.caption_monitor.is_captioning() if self.caption_monitor else False
                except Exception:
                    live, captioning = None, False

                # HEARTBEAT: write daemon state to a file so the capture-health
                # watchdog can verify health WITHOUT connecting to Chrome (the
                # Playwright re-attach every 2 min was re-rendering the page and
                # flashing the theme). No Chrome touch here at all.
                try:
                    connected = bool(self.caption_monitor and any(
                        p.connected for p in self.caption_monitor.profiles.values()))
                    age = ((datetime.now() - self._last_caption_ts).total_seconds()
                           if self._last_caption_ts else None)
                    hb = {"ts": time.time(), "state": self.state,
                          "meeting_live": live, "captioning": captioning,
                          "last_caption_age": age, "monitor_connected": connected}
                    hbpath = Path.home() / "pka" / "data" / "daemon_heartbeat.json"
                    hbpath.parent.mkdir(parents=True, exist_ok=True)
                    hbpath.write_text(json.dumps(hb))
                except Exception:
                    pass

                if live is True and not captioning and self.state != "TRANSCRIBING":
                    if self._silent_call_since is None:
                        self._silent_call_since = datetime.now()
                    elif ((datetime.now() - self._silent_call_since).total_seconds() > 75
                          and not self._silent_call_alarmed):
                        self._silent_call_alarmed = True
                        self._raise_alarm(
                            "PKA: meeting not being captured",
                            "You appear to be in a meeting but captions aren't being "
                            "captured. I'm trying to turn them on — please enable live "
                            "captions if this alert repeats.")
                else:
                    self._silent_call_since = None
                    self._silent_call_alarmed = False

                if self.state == "TRANSCRIBING" and self._last_caption_ts is not None:
                    silence = (datetime.now() - self._last_caption_ts).total_seconds()

                    meeting_live = None
                    if silence >= DOM_GRACE:
                        meeting_live = self._meeting_live_in_dom()  # True / False / None

                    # PROMPT CLEAN END: the call UI is gone from the page.
                    if meeting_live is False:
                        print(
                            f"[PKA Daemon] Meeting ended (call UI gone after {silence:.0f}s "
                            f"caption pause) - ending session"
                        )
                        self._on_call_end(datetime.now(), silence)
                        self._last_caption_ts = None
                        self._silence_alarm_fired = False
                        time.sleep(5)
                        continue

                    # REAL FAILURE alarm: DOM confirms still in the call, but captions quit.
                    if (silence >= self.caption_silence_alarm_seconds
                            and not self._silence_alarm_fired
                            and silence < self.caption_silence_end_seconds
                            and meeting_live is True):
                        self._silence_alarm_fired = True
                        self._raise_alarm(
                            "PKA: captions stopped",
                            f"Still in the meeting but no captions for {silence:.0f}s. "
                            f"If the meeting is minimized / in compact or pop-out view, "
                            f"Teams hides live captions — bring it to the main window "
                            f"(and ensure live captions are on). Capture resumes automatically."
                        )

                    # BACKSTOP END: DOM undetermined but long silence -> end anyway.
                    if silence >= self.caption_silence_end_seconds:
                        print(
                            f"[PKA Daemon] No captions for {silence:.0f}s "
                            f">= {self.caption_silence_end_seconds:.0f}s - ending session (backstop)"
                        )
                        self._on_call_end(datetime.now(), silence)
                        self._last_caption_ts = None
                        self._silence_alarm_fired = False
            except Exception as e:
                print(f"[PKA Daemon] End-watcher error: {e}")
            time.sleep(5)

    def _raise_alarm(self, title: str, message: str):
        """Surface a macOS notification for a silent-failure condition."""
        print(f"[PKA Daemon] ALARM: {title} - {message}")
        try:
            import subprocess
            subprocess.run(
                ["osascript", "-e",
                 f'display notification "{message}" with title "{title}" sound name "Basso"'],
                timeout=5, check=False
            )
        except Exception as e:
            print(f"[PKA Daemon] (alarm notification failed: {e})")

    def stop(self):
        """Stop the daemon"""
        if not self.is_running:
            return

        print("\n[PKA Daemon] Stopping...")
        self.is_running = False

        # If in call, end it
        if self.state == "TRANSCRIBING":
            self._on_call_end(datetime.now(), 0)

        # Stop chat sweeper
        if self.chat_sweeper:
            self.chat_sweeper.stop()
        if self.em_chat_sweeper:
            self.em_chat_sweeper.stop()
        if self.email_sweeper:
            self.email_sweeper.stop()

        # Stop caption monitor
        if self.caption_monitor:
            self.caption_monitor.stop()

        # Stop CDP manager (cleanup connections)
        if self.cdp_manager:
            import asyncio
            try:
                asyncio.run(self.cdp_manager.cleanup())
            except Exception as e:
                print(f"[PKA Daemon] Error cleaning up CDP manager: {e}")

        # Note: We don't stop Chrome processes - they stay running for next session
        # The launchd watchdog will monitor them independently

        # Remove PID file
        if os.path.exists(PID_FILE):
            os.remove(PID_FILE)

        print("[PKA Daemon] Stopped")

    def get_status(self) -> dict:
        """Get daemon status"""
        return {
            "running": self.is_running,
            "state": self.state,
            "current_session": self.current_session,
            "detection_mode": "caption-driven",
            "last_caption_ts": (
                self._last_caption_ts.isoformat() if self._last_caption_ts else None
            ),
            "transcript": (
                self.transcript_store.get_current_state()
                if self.transcript_store else None
            ),
            "caption_monitor": (
                self.caption_monitor.get_status()
                if self.caption_monitor else {"enabled": False}
            ),
            "active_hours": (
                self.active_hours.describe()
                if getattr(self, "active_hours", None) else {"enabled": False}
            )
        }

    def run_forever(self):
        """Run the daemon in foreground"""
        self.start()

        # Set up signal handlers
        def signal_handler(sig, frame):
            self.stop()
            sys.exit(0)

        signal.signal(signal.SIGINT, signal_handler)
        signal.signal(signal.SIGTERM, signal_handler)

        # Keep running
        while self.is_running:
            time.sleep(1)


def get_daemon_status() -> dict:
    """Check if daemon is running and get status"""
    if not os.path.exists(PID_FILE):
        return {"running": False, "pid": None}

    try:
        with open(PID_FILE, "r") as f:
            pid = int(f.read().strip())

        # Check if process exists
        os.kill(pid, 0)

        # Validate it's actually OUR daemon — a stale or reused PID must not
        # block startup forever. Confirm the process is running orchestrator.py.
        try:
            import subprocess
            cmd = subprocess.run(
                ["ps", "-p", str(pid), "-o", "command="],
                capture_output=True, text=True, timeout=3
            ).stdout
            if "orchestrator.py" not in cmd:
                # PID belongs to something else (stale/reused) -> clear the lock
                if os.path.exists(PID_FILE):
                    os.remove(PID_FILE)
                return {"running": False, "pid": None}
        except Exception:
            pass  # if ps fails, fall back to the os.kill result

        return {"running": True, "pid": pid}
    except (ProcessLookupError, ValueError):
        # Process doesn't exist
        if os.path.exists(PID_FILE):
            os.remove(PID_FILE)
        return {"running": False, "pid": None}


def main():
    """CLI for daemon control"""
    import argparse

    parser = argparse.ArgumentParser(description="PKA Daemon")
    parser.add_argument("action", nargs="?", default="run",
                       choices=["run", "start", "stop", "status"],
                       help="Daemon action")
    parser.add_argument("--no-speaker-id", action="store_true",
                       help="Disable caption-based speaker identification")
    parser.add_argument("--no-caption-monitor", action="store_true",
                       help="Disable Teams caption monitor for speaker identification")

    args = parser.parse_args()

    if args.action == "status":
        status = get_daemon_status()
        if status["running"]:
            print(f"PKA Daemon is running (PID: {status['pid']})")
        else:
            print("PKA Daemon is not running")
        return

    if args.action == "stop":
        status = get_daemon_status()
        if status["running"]:
            print(f"Stopping PKA Daemon (PID: {status['pid']})...")
            os.kill(status["pid"], signal.SIGTERM)
            time.sleep(1)
            print("Stopped")
        else:
            print("PKA Daemon is not running")
        return

    if args.action in ["run", "start"]:
        status = get_daemon_status()
        if status["running"]:
            print(f"PKA Daemon is already running (PID: {status['pid']})")
            return

        daemon = PKADaemon(
            enable_speaker_id=not args.no_speaker_id,
            enable_caption_monitor=not args.no_caption_monitor
        )

        daemon.run_forever()


if __name__ == "__main__":
    main()
