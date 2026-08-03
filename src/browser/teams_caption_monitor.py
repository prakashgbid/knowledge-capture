#!/usr/bin/env python3
"""
Teams Caption Monitor for Personal Knowledge Assistant
Monitors MS Teams live captions via Chrome DevTools Protocol (CDP)
Zero file I/O - all processing in memory
"""

import asyncio
import json
import re
import threading
import time
from datetime import datetime
from typing import Callable, Dict, List, Optional, Tuple
from dataclasses import dataclass, field

# Playwright for CDP connection
from playwright.async_api import async_playwright, Browser, Page, BrowserContext


@dataclass
class CaptionSegment:
    """A single caption segment with speaker and text"""
    speaker: str
    text: str
    timestamp: datetime
    profile: str  # Which Chrome profile (ECS or Workspace)

    def to_dict(self) -> dict:
        return {
            "speaker": self.speaker,
            "text": self.text,
            "timestamp": self.timestamp.isoformat(),
            "profile": self.profile
        }


@dataclass
class ChromeProfile:
    """Chrome profile configuration"""
    name: str
    profile_dir: str
    cdp_port: int
    connected: bool = False
    teams_page: Optional[Page] = None


class TeamsCaptionMonitor:
    """
    Monitors MS Teams live captions from multiple Chrome profiles.

    Connects to Chrome browsers via CDP (Chrome DevTools Protocol)
    and monitors caption DOM changes in real-time.

    Features:
    - Zero file I/O (all in memory)
    - Non-intrusive (uses isolated worlds)
    - Monitors multiple profiles simultaneously
    - Real-time caption extraction
    """

    # Chrome profile configurations loaded from config
    # Will be populated from daemon.yaml during initialization
    PROFILES = {}

    # Teams URL pattern
    TEAMS_URL_PATTERN = re.compile(r"teams\.microsoft\.com|teams\.live\.com")

    # Meeting URL patterns (indicates active meeting)
    MEETING_URL_PATTERNS = [
        re.compile(r"teams\.microsoft\.com.*/meeting"),
        re.compile(r"teams\.microsoft\.com.*/l/meetup-join"),
        re.compile(r"teams\.live\.com.*/meet"),
    ]

    # Caption parsing pattern: "Speaker Name: text" or "Speaker Name text"
    CAPTION_PATTERN = re.compile(r"^([^:]+?):\s*(.+)$")

    def __init__(self, config: dict = None):
        self.is_running = False
        self.profiles: Dict[str, ChromeProfile] = {}
        self.browsers: Dict[str, Browser] = {}
        self.contexts: Dict[str, BrowserContext] = {}

        # Playwright instances - IMPORTANT: reuse to prevent memory leaks
        self._playwrights: Dict[str, any] = {}  # profile_name -> playwright instance

        # Connection backoff tracking to prevent rapid retries
        self._connection_attempts: Dict[str, int] = {}  # profile_name -> attempt count
        self._last_connection_attempt: Dict[str, float] = {}  # profile_name -> timestamp
        self._max_backoff_seconds = 60  # Max wait between retries

        # Callbacks
        self._on_caption: Optional[Callable[[CaptionSegment], None]] = None
        self._on_connection_change: Optional[Callable[[str, bool], None]] = None

        # Caption deduplication
        self._last_captions: Dict[str, str] = {}  # profile -> last caption text

        # Track pages where captions have been enabled
        self._captions_enabled_pages: set = set()

        # Track pages being monitored (to avoid duplicate setup)
        self._monitored_pages: set = set()

        # Health monitoring - track last caption time per profile
        self._last_caption_time: Dict[str, float] = {}  # profile -> timestamp

        # In-meeting state per profile, refreshed each loop on the EXISTING page
        # connection (no extra CDP client). Used by the daemon to detect a meeting
        # that ENDED promptly (call UI gone) rather than waiting out caption-silence.
        self._meeting_live: Dict[str, Tuple[bool, float]] = {}  # profile -> (live, ts)
        # Consecutive signal-probe timeouts per profile. A wedged (but still
        # "connected") CDP link makes page.evaluate hang; we time it out and, after
        # a few in a row, force a reconnect — auto-recovering the "captions on
        # screen but daemon IDLE until a manual restart" stall (no kick needed).
        self._probe_timeouts: Dict[str, int] = {}

        # STICKY-CALL window: the last time ANY call signal was seen per profile.
        # Teams suspends the live-captions panel in compact/minimized/popped-out
        # views (no caption element exists to read), and call signals can briefly
        # vanish. For a grace window after the last signal we keep RE-ENABLING
        # captions on the Teams tabs so capture auto-resumes the instant the meeting
        # returns to a caption-capable view — instead of silently giving up.
        self._last_incall_ts: Dict[str, float] = {}  # profile -> timestamp
        self._STICKY_CALL_SECONDS = 150.0

        # Title of the tab that is ACTUALLY rendering captions (caption renderer
        # present). Used to name the session correctly — with several meeting tabs
        # open, the generic "last probed tab" title was often the wrong meeting.
        self._active_caption_title: Dict[str, str] = {}  # profile -> raw tab title

        # Throttle caption-enable attempts per page (was spamming the toggle / the
        # "Settings and more" button every loop). At most once per _ENABLE_COOLDOWN.
        self._caption_enable_attempt: Dict[int, float] = {}
        self._ENABLE_COOLDOWN = 20.0

        # Async event loop
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None

        # Initialize profiles from config (only enabled ones)
        if config and 'chrome_profiles' in config:
            for profile_key, profile_config in config['chrome_profiles'].items():
                # Only load enabled profiles
                if profile_config.get('enabled', True):
                    name = profile_config.get('name', profile_key)
                    self.profiles[name] = ChromeProfile(
                        name=name,
                        profile_dir=profile_config.get('profile_directory', 'Default'),
                        cdp_port=profile_config.get('cdp_port', 9222)
                    )
                    print(f"[CaptionMonitor] Loaded profile: {name} (port {profile_config.get('cdp_port')})")
        else:
            # Fallback: load hardcoded defaults (Workspace only)
            print("[CaptionMonitor] No config provided, using default Workspace profile")
            self.profiles["Workspace"] = ChromeProfile(
                name="Workspace",
                profile_dir="Profile 2",
                cdp_port=9222
            )

    def on_caption(self, callback: Callable[[CaptionSegment], None]):
        """Register callback for new caption segments"""
        self._on_caption = callback

    def on_connection_change(self, callback: Callable[[str, bool], None]):
        """Register callback for connection status changes"""
        self._on_connection_change = callback

    def _emit_caption(self, segment: CaptionSegment):
        """Emit a caption segment to callback"""
        # Deduplicate - skip if same as last caption for this profile
        last_key = f"{segment.profile}:{segment.speaker}"
        last_text = self._last_captions.get(last_key, "")

        if segment.text == last_text:
            return  # Skip duplicate

        self._last_captions[last_key] = segment.text

        # Update health monitoring timestamp
        self._last_caption_time[segment.profile] = time.time()

        if self._on_caption:
            try:
                self._on_caption(segment)
            except Exception as e:
                print(f"[CaptionMonitor] Callback error: {e}")

    def _emit_connection_change(self, profile: str, connected: bool):
        """Emit connection status change"""
        if self._on_connection_change:
            try:
                self._on_connection_change(profile, connected)
            except Exception as e:
                print(f"[CaptionMonitor] Connection callback error: {e}")

    def _get_backoff_seconds(self, profile_name: str) -> float:
        """Calculate backoff time based on connection attempts"""
        attempts = self._connection_attempts.get(profile_name, 0)
        # Exponential backoff: 3, 6, 12, 24, 48, 60 (capped) seconds
        backoff = min(3 * (2 ** attempts), self._max_backoff_seconds)
        return backoff

    def _should_attempt_connection(self, profile_name: str) -> bool:
        """Check if enough time has passed since last connection attempt"""
        last_attempt = self._last_connection_attempt.get(profile_name, 0)
        backoff = self._get_backoff_seconds(profile_name)
        return (time.time() - last_attempt) >= backoff

    async def _cleanup_playwright(self, profile_name: str):
        """Safely cleanup playwright instance for a profile"""
        if profile_name in self._playwrights:
            try:
                pw = self._playwrights[profile_name]
                await pw.stop()
                print(f"[CaptionMonitor] Cleaned up playwright for {profile_name}")
            except Exception as e:
                print(f"[CaptionMonitor] Error cleaning up playwright for {profile_name}: {e}")
            finally:
                del self._playwrights[profile_name]

    async def _connect_to_browser(self, profile: ChromeProfile) -> bool:
        """Connect to a Chrome browser via CDP"""
        # Check backoff - don't retry too quickly
        if not self._should_attempt_connection(profile.name):
            return False

        self._last_connection_attempt[profile.name] = time.time()
        cdp_url = f"http://127.0.0.1:{profile.cdp_port}"  # Use IPv4 to avoid ::1 connection issues
        playwright = None

        try:
            print(f"[CaptionMonitor] Connecting to {profile.name} on port {profile.cdp_port}...")

            # MEMORY LEAK FIX: Reuse existing Playwright instance if available
            if profile.name in self._playwrights:
                playwright = self._playwrights[profile.name]
                print(f"[CaptionMonitor] Reusing existing Playwright instance for {profile.name}")
            else:
                # Create new playwright instance only if none exists
                playwright = await async_playwright().start()
                self._playwrights[profile.name] = playwright
                print(f"[CaptionMonitor] Created new Playwright instance for {profile.name}")

            # Connect to browser
            browser = await playwright.chromium.connect_over_cdp(cdp_url)

            # Store browser instance
            self.browsers[profile.name] = browser

            # Get the default context (existing browser session)
            contexts = browser.contexts
            if contexts:
                self.contexts[profile.name] = contexts[0]
                profile.connected = True
                # Reset backoff on successful connection
                self._connection_attempts[profile.name] = 0
                print(f"[CaptionMonitor] Connected to {profile.name} ({len(contexts[0].pages)} tabs)")
                self._emit_connection_change(profile.name, True)
                return True
            else:
                print(f"[CaptionMonitor] No contexts found for {profile.name}")
                # Increment backoff
                self._connection_attempts[profile.name] = self._connection_attempts.get(profile.name, 0) + 1
                return False

        except Exception as e:
            print(f"[CaptionMonitor] Failed to connect to {profile.name}: {e}")
            # MEMORY LEAK FIX: Keep Playwright instance for reuse, only cleanup browser
            # Close browser connection if it was created
            if profile.name in self.browsers:
                try:
                    await self.browsers[profile.name].close()
                except Exception:
                    pass
                del self.browsers[profile.name]

            # Increment backoff for next attempt
            self._connection_attempts[profile.name] = self._connection_attempts.get(profile.name, 0) + 1
            profile.connected = False
            self._emit_connection_change(profile.name, False)
            return False

    async def _reset_connection(self, profile: ChromeProfile, reason: str = ""):
        """SELF-HEAL: tear down a stale/dead CDP connection so the next loop
        iteration reconnects fresh. Clears cached browser/context and forgets the
        monitored-page set (its id() handles are stale) so caption observers
        re-bind after reconnect. Root-causes the 'captions on screen but daemon
        IDLE until manual restart' class of failure (no restart needed anymore)."""
        print(f"[CaptionMonitor] Self-heal: re-attaching {profile.name} connection ({reason})")
        profile.connected = False
        # IMPORTANT: do NOT call browser.close() here. On a connect_over_cdp browser
        # that can tear down / destabilize the real Chrome, which the chrome-watchdog
        # then relaunches every ~15s = a visible window flicker. We only drop our
        # Python-side handles; connect_over_cdp re-attaches to the still-running Chrome.
        self.browsers.pop(profile.name, None)
        self.contexts.pop(profile.name, None)
        # ids in _monitored_pages belong to now-dead page objects; drop them all so
        # live tabs get a fresh observer binding on reconnect.
        self._monitored_pages.clear()
        try:
            self._emit_connection_change(profile.name, False)
        except Exception:
            pass

    async def _connection_alive(self, profile: ChromeProfile, teams_pages: List[Page]) -> bool:
        """Liveness probe — CONSERVATIVE: only reports dead when the CDP link itself
        is genuinely disconnected (browser.is_connected() == False). We deliberately
        do NOT reset on a single page.evaluate() failure: a backgrounded/just-
        navigated tab can throw transiently, and resetting on that caused a
        reset-every-loop storm that the chrome-watchdog turned into a 15s window
        flicker. A truly stale page is handled by the per-page re-bind instead."""
        browser = self.browsers.get(profile.name)
        try:
            if browser is not None and not browser.is_connected():
                return False
        except Exception:
            return False
        return True

    async def _find_teams_tabs(self, profile: ChromeProfile) -> List[Page]:
        """Find all Teams tabs in a browser context"""
        teams_pages = []

        if profile.name not in self.contexts:
            return teams_pages

        context = self.contexts[profile.name]

        for page in context.pages:
            try:
                url = page.url
                if self.TEAMS_URL_PATTERN.search(url):
                    teams_pages.append(page)
                    print(f"[CaptionMonitor] Found Teams tab in {profile.name}: {url[:50]}...")
            except Exception as e:
                pass  # Page might be closed

        return teams_pages

    async def _is_in_meeting(self, page: Page) -> bool:
        """Is the page in an active Teams meeting? Determined by a 5-SIGNAL probe
        OR'd together, so captions are only ONE of several signals — never a single
        point of failure. Stores the per-signal breakdown (for the daemon's
        silent-miss alarm) and logs which signals fire (for live selector tuning)."""
        try:
            sig = await self._meeting_signals(page)
            self._last_signals = sig
            # PRE-JOIN screen is NOT an active call (you haven't joined yet), so it
            # must NOT count as in_call — otherwise the silent-miss alarm would fire
            # while you're still choosing audio/video on the join screen.
            prejoin = bool(sig.get("prejoin"))
            in_call = (not prejoin) and bool(
                sig.get("caption") or sig.get("leave")
                or sig.get("controls") or sig.get("stage") or sig.get("timer"))
            # Throttled live-tuning log: shows exactly which signals are present,
            # so on a real call we can confirm/prune the non-caption selectors.
            if in_call or prejoin:
                now = time.time()
                if now - getattr(self, "_last_sig_log", 0) > 20:
                    self._last_sig_log = now
                    on = [k for k in ("caption", "leave", "controls", "stage",
                                      "timer", "prejoin") if sig.get(k)]
                    state = "PRE_JOIN" if prejoin else "IN_CALL"
                    print(f"[MeetingState] state={state} signals={on} "
                          f"title={str(sig.get('title',''))[:45]}")
            return in_call
        except Exception:
            return False

    # 5-point meeting-state probe (read-only). Each signal is INDEPENDENT; the
    # caller OR's them so no single one is required. Selectors are a broad
    # candidate set; the live-tuning log reveals which actually fire on a real
    # call so they can be confirmed/pruned. The caption renderer is validated.
    _SIGNAL_PROBE = r"""
    () => {
      const has = (s) => { try { return !!document.querySelector(s); } catch(e){ return false; } };
      const ANY = (arr) => arr.some(has);
      return {
        // S1 — live caption renderer (validated)
        caption: ANY([
          '[data-tid="closed-captions-v2-items-renderer"]',
          '[data-tid="closed-caption-renderer-wrapper"]',
          '[data-tid="closed-caption-v2-window-wrapper"]',
          '[data-tid="closed-caption-text"]'
        ]),
        // S2 — leave / hang-up control (VALIDATED 2026-06-03 live in-call)
        leave: ANY([
          '[data-tid="hangup-main-btn"]','[data-tid="ubar-horizontal-end"]',
          'button[aria-label="Leave" i]','[data-tid="hangup-button"]'
        ]),
        // S3 — in-call meeting toolbar / controls (VALIDATED: the "ubar" toolbar
        // only exists in an active call; holds Chat/People/Mic/Camera/Leave + timer)
        controls: ANY([
          '[data-tid="ubar-toolbar-wrapper"]','[data-tid="ubar-horizontal-middle-end"]',
          '[aria-label="Meeting controls"]','[aria-label="Calling controls"]',
          '[aria-label="Mute mic" i]','[aria-label="Unmute mic" i]'
        ]),
        // S4 — meeting stage / shared-content view (VALIDATED)
        stage: ANY([
          '[data-tid="modern-stage-wrapper"]','[data-tid="stage-layouts-renderer"]',
          '[aria-label="Shared content view"]'
        ]),
        // S5 — call timer lives in the toolbar wrapper (redundant in-call signal)
        timer: ANY([
          '[data-tid="ubar-toolbar-wrapper"]','[data-tid="call-duration"]'
        ]),
        // PRE-START / joining screen (VALIDATED 2026-06-03 against a live pre-join):
        // this means a meeting is imminent but NOT yet joined. Must be excluded
        // from in_call (toggle-video etc. also render here).
        prejoin: ANY([
          '[data-tid="calling-prejoin-screen"]',
          '[data-tid="calling-prejoin-render-content-container"]',
          '[data-tid="prejoin-header-content"]',
          '[data-tid="prejoin-v2-video-preview"]',
          '[data-tid="prejoin-join-button"]'
        ]),
        title: (document.title || '').slice(0, 80),
        url: (location.href || '').slice(0, 80),
      };
    }
    """

    async def _meeting_signals(self, page) -> dict:
        """Run the 5-signal probe on an existing page (read-only). Returns the
        breakdown dict; opens no new connection."""
        try:
            # HARD TIMEOUT: page.evaluate has no built-in timeout, so a wedged CDP
            # link would hang here and freeze the ENTIRE monitor loop (detection
            # stuck at its last value = the "silent stall" that needed a manual
            # daemon kick). Bound it, and flag a timeout so the loop can reconnect.
            try:
                sig = await asyncio.wait_for(
                    page.evaluate(self._SIGNAL_PROBE), timeout=8)
            except asyncio.TimeoutError:
                return {"__timeout__": True}
            # URL pattern is a weak extra hint, folded into 'stage'.
            try:
                for pattern in self.MEETING_URL_PATTERNS:
                    if pattern.search(page.url or ""):
                        sig["stage"] = True
                        break
            except Exception:
                pass
            return sig or {}
        except Exception:
            return {}

    async def _try_enable_captions(self, page: Page, profile: ChromeProfile) -> bool:
        """
        Try to enable captions on a Teams page.
        Returns True if captions are now available.
        """
        try:
            # Already on? nothing to do.
            if await self._are_captions_enabled(page):
                return True

            # THROTTLE: only attempt at most once per cooldown per page. Prevents the
            # every-loop spamming that was opening menus / toggling captions.
            pid = id(page)
            now = time.time()
            if now - self._caption_enable_attempt.get(pid, 0) < self._ENABLE_COOLDOWN:
                return False
            self._caption_enable_attempt[pid] = now

            # ONLY the keyboard shortcut (Cmd+Shift+U). We deliberately do NOT click
            # toolbar/menu buttons by text — "Settings and more" matched "more" and got
            # clicked repeatedly. The keyboard toggle never hits the wrong control.
            print(f"[CaptionMonitor] Trying to enable captions for {profile.name}...")
            await page.keyboard.press("Meta+Shift+KeyU")
            await asyncio.sleep(2)
            if await self._are_captions_enabled(page):
                print(f"[CaptionMonitor] ✓ Captions enabled (keyboard) for {profile.name}")
                return True
            return False

        except Exception as e:
            print(f"[CaptionMonitor] Error in _try_enable_captions for {profile.name}: {e}")
            return False

    async def _are_captions_enabled(self, page: Page) -> bool:
        """Check if captions are already enabled on the page"""
        try:
            captions_check_script = """
            () => {
                // Check for caption container presence
                const captionSelectors = [
                    '[data-tid="closed-captions-renderer"]',
                    '[data-tid="live-captions-renderer"]',
                    '.ts-captions-container',
                    '[class*="captions-container"]',
                    '[class*="caption-container"]',
                    '[data-tid*="caption"]'
                ];

                for (const selector of captionSelectors) {
                    const el = document.querySelector(selector);
                    if (el && el.innerText && el.innerText.trim().length > 0) {
                        return true;
                    }
                }

                return false;
            }
            """

            return await page.evaluate(captions_check_script)

        except Exception as e:
            return False

    async def _enable_captions(self, page: Page, profile: ChromeProfile) -> bool:
        """
        Auto-enable live captions in Teams meeting.

        Uses multiple methods:
        1. Keyboard shortcut (Cmd+Shift+U on Mac)
        2. Click the captions button in the meeting controls
        """
        page_id = id(page)

        # Skip if already enabled for this page
        if page_id in self._captions_enabled_pages:
            return True

        try:
            print(f"[CaptionMonitor] Attempting to enable captions for {profile.name}...")

            # Method 1: Try keyboard shortcut first (most reliable)
            # Cmd+Shift+U on Mac toggles captions
            await page.keyboard.press("Meta+Shift+KeyU")
            print(f"[CaptionMonitor] Sent Cmd+Shift+U to enable captions")

            # Wait a moment for captions to appear
            await asyncio.sleep(2)

            # Check if captions appeared
            if await self._are_captions_enabled(page):
                print(f"[CaptionMonitor] Captions enabled via keyboard shortcut for {profile.name}")
                self._captions_enabled_pages.add(page_id)
                return True

            # Method 2: Try clicking the caption button via DOM
            enable_via_click_script = """
            async () => {
                // First, try to find and click the "More" button to open menu
                const moreButtons = [
                    '[data-tid="callingButtons-showMoreBtn"]',
                    '[aria-label*="More"]',
                    '[aria-label*="more actions"]',
                    'button[id*="more"]'
                ];

                let moreBtn = null;
                for (const selector of moreButtons) {
                    moreBtn = document.querySelector(selector);
                    if (moreBtn) break;
                }

                if (moreBtn) {
                    moreBtn.click();
                    await new Promise(r => setTimeout(r, 500));
                }

                // Now look for captions option in menu
                const captionButtons = [
                    '[data-tid="toggle-captions"]',
                    '[aria-label*="caption"]',
                    '[aria-label*="Caption"]',
                    '[data-tid*="caption"]',
                    'button[id*="caption"]',
                    // Menu items
                    '[role="menuitem"][aria-label*="caption"]',
                    '[role="menuitemcheckbox"][aria-label*="caption"]'
                ];

                for (const selector of captionButtons) {
                    const btn = document.querySelector(selector);
                    if (btn) {
                        btn.click();
                        return true;
                    }
                }

                // Try finding by text content
                const allButtons = document.querySelectorAll('button, [role="menuitem"], [role="menuitemcheckbox"]');
                for (const btn of allButtons) {
                    const text = btn.innerText?.toLowerCase() || '';
                    const label = btn.getAttribute('aria-label')?.toLowerCase() || '';
                    if (text.includes('caption') || label.includes('caption')) {
                        btn.click();
                        return true;
                    }
                }

                return false;
            }
            """

            clicked = await page.evaluate(enable_via_click_script)

            if clicked:
                await asyncio.sleep(2)
                if await self._are_captions_enabled(page):
                    print(f"[CaptionMonitor] Captions enabled via button click for {profile.name}")
                    self._captions_enabled_pages.add(page_id)
                    return True

            print(f"[CaptionMonitor] Could not auto-enable captions for {profile.name}")
            return False

        except Exception as e:
            print(f"[CaptionMonitor] Error enabling captions for {profile.name}: {e}")
            return False

    async def _setup_caption_observer(self, page: Page, profile: ChromeProfile):
        """Set up MutationObserver to watch for caption changes"""

        # JavaScript to inject - monitors caption container
        observer_script = """
        () => {
            // Store for tracking processed captions
            window.__pka_caption_monitor = window.__pka_caption_monitor || {
                lastCaptions: new Map(),
                observer: null
            };

            const monitor = window.__pka_caption_monitor;

            // Find caption container - Teams uses various selectors
            const findCaptionContainer = () => {
                // Try multiple selectors that Teams might use. The v2 ones are
                // VALIDATED LIVE 2026-05-30 and listed first.
                const selectors = [
                    '[data-tid="closed-caption-v2-virtual-list-content"]',
                    '[data-tid="closed-caption-v2-window-wrapper"]',
                    '[data-tid="closed-caption-renderer-wrapper"]',
                    '[data-tid="closed-captions-renderer"]',
                    '[data-tid="live-captions-renderer"]',
                    '.ts-captions-container',
                    '.caption-container',
                    '[class*="caption"]',
                    '[class*="Caption"]',
                    '[data-tid*="caption"]'
                ];

                for (const selector of selectors) {
                    const el = document.querySelector(selector);
                    if (el) return el;
                }
                return null;
            };

            // Check if a line looks like a speaker name (not spoken text)
            const isSpeakerName = (text) => {
                // Speaker names are typically short, capitalized, may have comma (Last, First)
                // and don't contain common speech patterns
                if (!text || text.length > 50) return false;
                if (text.length < 2) return false;

                // "You" or "You." is a special speaker indicator
                if (text === 'You' || text === 'You.') return true;

                // Check for "Last, First" or "Last, First MI" pattern (handles middle initials)
                if (/^[A-Z][a-z]+,\\s+[A-Z]/.test(text)) return true;

                // Check for "First Last" pattern (2-3 words, all capitalized, handles middle initials)
                if (/^[A-Z][a-z]+(?:\\s+[A-Z](?:[a-z]+)?){1,2}$/.test(text)) return true;

                return false;
            };

            // Extract captions from container - handles Teams v2 format
            // Teams shows: "Speaker Name" on one line, then text on next line(s)
            const extractCaptions = () => {
                const container = findCaptionContainer();
                if (!container) return [];

                const captions = [];
                const text = container.innerText?.trim();

                if (!text) return [];

                // Split by newlines
                const lines = text.split('\\n').map(l => l.trim()).filter(l => l.length > 0);

                let currentSpeaker = 'Unknown';

                for (let i = 0; i < lines.length; i++) {
                    const line = lines[i];

                    if (isSpeakerName(line)) {
                        // This is a speaker name - use for subsequent text
                        currentSpeaker = line === 'You' || line === 'You.' ? 'You' : line;
                    } else {
                        // This is spoken text
                        captions.push({
                            speaker: currentSpeaker,
                            text: line
                        });
                    }
                }

                return captions;
            };

            // Check for new captions
            const checkForNewCaptions = () => {
                const captions = extractCaptions();
                const newCaptions = [];

                for (const caption of captions) {
                    const key = caption.speaker + ':' + caption.text;
                    if (!monitor.lastCaptions.has(key)) {
                        monitor.lastCaptions.set(key, Date.now());
                        newCaptions.push(caption);
                    }
                }

                // Clean old entries (older than 30 seconds)
                const now = Date.now();
                for (const [key, time] of monitor.lastCaptions) {
                    if (now - time > 30000) {
                        monitor.lastCaptions.delete(key);
                    }
                }

                return newCaptions;
            };

            // Set up observer
            if (monitor.observer) {
                monitor.observer.disconnect();
            }

            // Use MutationObserver on document body to catch caption container changes
            monitor.observer = new MutationObserver((mutations) => {
                // Debounce - wait a bit for DOM to settle
                clearTimeout(monitor.debounceTimer);
                monitor.debounceTimer = setTimeout(() => {
                    const newCaptions = checkForNewCaptions();
                    if (newCaptions.length > 0 && window.__pka_caption_callback) {
                        window.__pka_caption_callback(JSON.stringify(newCaptions));
                    }
                }, 100);
            });

            monitor.observer.observe(document.body, {
                childList: true,
                subtree: true,
                characterData: true
            });

            // Expose a POLL hook so the daemon can pull new captions directly over
            // CDP (immune to background-tab timer throttling). It uses the SAME
            // dedup Map as the observer, so the two never produce duplicates.
            window.__pka_caption_poll = checkForNewCaptions;

            // Initial check
            return checkForNewCaptions();
        }
        """

        try:
            # Expose callback function
            async def handle_caption_callback(data: str):
                try:
                    captions = json.loads(data)
                    for caption in captions:
                        segment = CaptionSegment(
                            speaker=caption.get("speaker", "Unknown"),
                            text=caption.get("text", ""),
                            timestamp=datetime.now(),
                            profile=profile.name
                        )
                        self._emit_caption(segment)
                except Exception as e:
                    print(f"[CaptionMonitor] Parse error: {e}")

            # SELF-HEAL (#136): a stale __pka_caption_callback binding from a prior
            # connection survives on the page, so expose_function raises
            # "...has been already registered" and (previously) aborted the whole
            # setup → meeting detected but NO captions captured + alarm spam.
            # Treat "already registered" as benign: the binding is present; we just
            # need to (re)attach the in-page observer below, which calls the existing
            # window.__pka_caption_callback. Clear any dead in-page observer/poll
            # first so the re-attached observer is the live one.
            try:
                await page.expose_function("__pka_caption_callback", handle_caption_callback)
            except Exception as ex:
                if "already registered" in str(ex).lower():
                    try:
                        await page.evaluate(
                            "() => { try { if (window.__pka_observer) "
                            "{ window.__pka_observer.disconnect(); } } catch(e){} }")
                    except Exception:
                        pass
                    print(f"[CaptionMonitor] caption binding already present for "
                          f"{profile.name}; re-attaching observer to it")
                else:
                    raise

            # Run observer setup (re)attaches the MutationObserver + poll fn to the
            # existing/new callback binding.
            initial_captions = await page.evaluate(observer_script)

            # Process initial captions
            if initial_captions:
                for caption in initial_captions:
                    segment = CaptionSegment(
                        speaker=caption.get("speaker", "Unknown"),
                        text=caption.get("text", ""),
                        timestamp=datetime.now(),
                        profile=profile.name
                    )
                    self._emit_caption(segment)

            print(f"[CaptionMonitor] Caption observer set up for {profile.name}")
            profile.teams_page = page
            return True

        except Exception as e:
            print(f"[CaptionMonitor] Failed to set up observer for {profile.name}: {e}")
            return False

    async def _monitor_loop(self):
        """Main monitoring loop"""
        print("[CaptionMonitor] Starting monitoring loop...")

        # Track when we last tried to enable captions per page
        caption_enable_attempts = {}

        while self.is_running:
            # Try to connect to disconnected profiles
            for name, profile in self.profiles.items():
                if not profile.connected:
                    await self._connect_to_browser(profile)

            # Check all connected profiles for Teams meetings
            for name, profile in self.profiles.items():
                if not profile.connected:
                    continue

                try:
                    # Find Teams tabs
                    teams_pages = await self._find_teams_tabs(profile)

                    # SELF-HEAL (#136): if the CDP link is dead or the cached page
                    # handles are stale, reconnect fresh next iteration rather than
                    # silently reading "no meeting" forever (the bug that needed a
                    # manual daemon restart whenever a call started after a prior one).
                    if not await self._connection_alive(profile, teams_pages):
                        await self._reset_connection(profile, "liveness probe failed")
                        continue

                    # AGGREGATE in-meeting across ALL Teams tabs for this profile.
                    # BUGFIX: this was set per-page inside the loop, so with multiple
                    # Teams tabs open it reflected only the LAST tab — meaning a live
                    # call in any other tab read as "not in meeting", which (a) silenced
                    # the silent-miss alarm and (b) confused end-detection. Now it's
                    # True if ANY tab is in a call.
                    prof_in_meeting = False
                    probe_ok = False        # at least one probe returned cleanly
                    probe_timeout = False   # at least one probe hit the CDP timeout
                    for page in teams_pages:
                        page_id = id(page)

                        # Refresh per-page in-meeting flag (sets self._last_signals for
                        # this page, used below). No new CDP client is opened.
                        try:
                            pim = await self._is_in_meeting(page)
                        except Exception:
                            pim = False
                        _ls = self._last_signals or {}
                        if _ls.get("__timeout__"):
                            probe_timeout = True
                        elif _ls:
                            probe_ok = True
                        prof_in_meeting = prof_in_meeting or pim
                        # Remember the title of the tab that is ACTUALLY rendering
                        # captions — that's the meeting we're capturing, so the
                        # session should be named after it (not a neighbouring tab).
                        try:
                            _sig = self._last_signals or {}
                            if _sig.get("caption") and _sig.get("title"):
                                self._active_caption_title[profile.name] = _sig["title"]
                        except Exception:
                            pass

                        # Skip if already monitoring this page with captions working
                        if page_id in self._monitored_pages:
                            # DAEMON-SIDE CAPTION POLL (throttle-immune backstop):
                            # pull any new captions directly over CDP. The in-page
                            # MutationObserver can be throttled when the tab is deeply
                            # backgrounded; this poll is driven by the daemon, not the
                            # page's timers, so it keeps capturing regardless of focus.
                            # Shares the in-page dedup Map -> no duplicates.
                            try:
                                polled = await asyncio.wait_for(page.evaluate(
                                    "() => (window.__pka_caption_poll ? "
                                    "window.__pka_caption_poll() : [])"), timeout=6)
                                for c in (polled or []):
                                    self._emit_caption(CaptionSegment(
                                        speaker=c.get("speaker", "Unknown"),
                                        text=c.get("text", ""),
                                        timestamp=datetime.now(),
                                        profile=profile.name))
                            except Exception:
                                pass
                            # SELF-HEAL (#136): captions are visibly rendering but our
                            # in-page hook (__pka_caption_poll) is gone — the page
                            # navigated or the observer was torn down between back-to-
                            # back calls, so the poll above returns nothing and the call
                            # is silently missed. Re-bind the observer so capture resumes
                            # with NO daemon restart.
                            try:
                                _s = self._last_signals or {}
                                if _s.get("caption"):
                                    alive = await asyncio.wait_for(page.evaluate(
                                        "() => typeof window.__pka_caption_poll === 'function'"),
                                        timeout=6)
                                    if not alive:
                                        print(f"[CaptionMonitor] Self-heal: re-binding caption "
                                              f"observer in {profile.name}")
                                        await self._setup_caption_observer(page, profile)
                            except Exception:
                                pass
                            # INSTANT-CALL SAFETY: Teams v2 is a SPA, so an unplanned
                            # 1:1/group call can START inside this already-monitored tab.
                            # If we're in a call but the caption renderer isn't present,
                            # captions were never turned on for THIS call -> the poll
                            # stays empty and the call is silently missed. Re-enable
                            # (idempotent + throttled; only fires when renderer absent,
                            # so it can never toggle live captions back OFF).
                            try:
                                sig = self._last_signals or {}
                                in_call = (sig.get("caption") or sig.get("leave")
                                           or sig.get("controls") or sig.get("stage")
                                           or sig.get("timer"))
                                # Sticky grace: keep re-enabling for a window after the
                                # last call signal, so a compact/minimized/popped-out
                                # blip (where Teams hides the captions panel and signals
                                # vanish) doesn't silently end capture — it resumes the
                                # moment the meeting is back in a caption-capable view.
                                recently = (time.time() - self._last_incall_ts.get(
                                    profile.name, 0)) < self._STICKY_CALL_SECONDS
                                if (in_call or recently) and not sig.get("caption"):
                                    await self._try_enable_captions(page, profile)
                            except Exception:
                                pass
                            continue

                        # Reuse the in-meeting result computed at the top of the loop.
                        in_meeting = pim

                        if in_meeting:
                            print(f"[CaptionMonitor] Meeting detected in {profile.name}")

                            # Try to enable captions
                            captions_on = await self._try_enable_captions(page, profile)

                            if captions_on:
                                # Set up caption observer
                                success = await self._setup_caption_observer(page, profile)
                                if success:
                                    self._monitored_pages.add(page_id)
                                    profile.teams_page = page
                        else:
                            # Even if meeting not detected, try to enable captions periodically
                            # This helps when Teams v2 UI detection fails.
                            # (NOTE: never `import time` here — a function-local import makes
                            # `time` local for the WHOLE method, so time.time() below would
                            # raise "cannot access local variable 'time'" on other branches.)
                            now = time.time()
                            last_attempt = caption_enable_attempts.get(page_id, 0)

                            # Try every 30 seconds if not already monitoring
                            if now - last_attempt > 30:
                                caption_enable_attempts[page_id] = now
                                captions_on = await self._try_enable_captions(page, profile)

                                if captions_on:
                                    print(f"[CaptionMonitor] Captions found in {profile.name} (meeting detection bypassed)")
                                    success = await self._setup_caption_observer(page, profile)
                                    if success:
                                        self._monitored_pages.add(page_id)
                                        profile.teams_page = page

                    # SELF-HEAL: if every probe this cycle timed out (a wedged CDP
                    # link) while the browser still reports "connected", the loop
                    # would otherwise read "no meeting" forever — the silent stall
                    # that used to need a manual daemon kick. After a few consecutive
                    # all-timeout cycles, drop our handles and reconnect fresh.
                    if teams_pages and probe_timeout and not probe_ok:
                        self._probe_timeouts[profile.name] = \
                            self._probe_timeouts.get(profile.name, 0) + 1
                        if self._probe_timeouts[profile.name] >= 3:
                            await self._reset_connection(
                                profile, "signal probe timed out repeatedly")
                            self._probe_timeouts[profile.name] = 0
                            continue
                    else:
                        self._probe_timeouts[profile.name] = 0

                    # Publish the AGGREGATED in-meeting flag (True if ANY tab is in a
                    # call) so is_meeting_live() + the silent-miss alarm see live calls
                    # in any tab, including instant calls.
                    self._meeting_live[profile.name] = (prof_in_meeting, time.time())
                    if prof_in_meeting:
                        self._last_incall_ts[profile.name] = time.time()

                except Exception as e:
                    # Browser might be disconnected
                    print(f"[CaptionMonitor] Error monitoring {name}: {e}")
                    profile.connected = False
                    profile.teams_page = None

                    # MEMORY LEAK FIX: Close browser but keep Playwright instance for reuse
                    if name in self.browsers:
                        try:
                            await self.browsers[name].close()
                        except Exception:
                            pass
                        del self.browsers[name]

                    self._emit_connection_change(name, False)

            # Clean up stale page references
            await self._cleanup_stale_pages()

            # Sleep before next check
            await asyncio.sleep(3)  # Check frequently for meeting detection

    async def _cleanup_stale_pages(self):
        """Remove references to closed pages and detect stalled caption monitoring"""
        for name, profile in self.profiles.items():
            if profile.teams_page:
                try:
                    # Try to access the page - if it fails, it's closed
                    _ = profile.teams_page.url

                    # Health check: If we haven't received captions in 60 seconds
                    # but the page is still being monitored, reset it
                    page_id = id(profile.teams_page)
                    if page_id in self._monitored_pages:
                        last_caption = self._last_caption_time.get(name, 0)
                        time_since_caption = time.time() - last_caption

                        # If no captions for 60 seconds, assume monitoring stalled
                        if last_caption > 0 and time_since_caption > 60:
                            print(f"[CaptionMonitor] No captions from {name} for {int(time_since_caption)}s, resetting observer")
                            self._monitored_pages.discard(page_id)
                            self._captions_enabled_pages.discard(page_id)
                            profile.teams_page = None
                            # Don't clear last_caption_time - we want to track the gap

                except Exception:
                    # Page is closed
                    page_id = id(profile.teams_page)
                    self._monitored_pages.discard(page_id)
                    self._captions_enabled_pages.discard(page_id)
                    profile.teams_page = None
                    print(f"[CaptionMonitor] Page closed for {name}, resetting")

    def _run_async_loop(self):
        """Run the async event loop in a thread"""
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)

        try:
            self._loop.run_until_complete(self._monitor_loop())
        except Exception as e:
            print(f"[CaptionMonitor] Loop error: {e}")
        finally:
            # Clean up all playwright instances before closing loop
            try:
                self._loop.run_until_complete(self._async_cleanup_all())
            except Exception as e:
                print(f"[CaptionMonitor] Error during final cleanup: {e}")
            self._loop.close()

    def start(self):
        """Start the caption monitor"""
        if self.is_running:
            print("[CaptionMonitor] Already running")
            return

        print("[CaptionMonitor] Starting...")
        self.is_running = True

        # Start async loop in thread
        self._thread = threading.Thread(target=self._run_async_loop, daemon=True)
        self._thread.start()

        print("[CaptionMonitor] Started")

    async def _async_cleanup_all(self):
        """Async cleanup of all playwright instances"""
        for profile_name in list(self._playwrights.keys()):
            await self._cleanup_playwright(profile_name)

    def stop(self):
        """Stop the caption monitor"""
        if not self.is_running:
            return

        print("[CaptionMonitor] Stopping...")
        self.is_running = False

        # Wait for thread
        if self._thread:
            self._thread.join(timeout=5)

        # Clean up playwright instances (run in event loop if available)
        if self._loop and not self._loop.is_closed():
            try:
                # Schedule cleanup in the event loop
                future = asyncio.run_coroutine_threadsafe(
                    self._async_cleanup_all(), self._loop
                )
                future.result(timeout=5)
            except Exception as e:
                print(f"[CaptionMonitor] Error during async cleanup: {e}")

        # Fallback sync cleanup if async failed
        for profile_name in list(self._playwrights.keys()):
            try:
                pw = self._playwrights[profile_name]
                # Try sync close if available
                if hasattr(pw, '_impl_obj') and hasattr(pw._impl_obj, '_browser_type'):
                    pass  # Already handled async
            except Exception:
                pass
            finally:
                if profile_name in self._playwrights:
                    del self._playwrights[profile_name]

        # Clean up profile state
        for name, profile in self.profiles.items():
            profile.connected = False
            profile.teams_page = None

        self.browsers.clear()
        self.contexts.clear()
        self._monitored_pages.clear()
        self._captions_enabled_pages.clear()
        self._playwrights.clear()
        self._connection_attempts.clear()
        self._last_connection_attempt.clear()

        print("[CaptionMonitor] Stopped")

    def is_meeting_live(self) -> Optional[bool]:
        """True if any watched page currently shows a live Teams call, False if a
        watched page shows NO call, None if we have no fresh signal. Read from the
        flag refreshed in the monitor loop on the existing page connection — opens
        no new CDP client. Stale readings (>30s old) are ignored."""
        now = time.time()
        fresh = [live for (live, ts) in self._meeting_live.values() if now - ts < 30]
        if not fresh:
            return None
        return any(fresh)

    def is_captioning(self) -> bool:
        """True if the caption renderer is currently present (captions actually
        visible/flowing) per the latest 5-signal probe."""
        try:
            return bool(getattr(self, "_last_signals", {}).get("caption"))
        except Exception:
            return False

    def get_status(self) -> dict:
        """Get current monitor status"""
        return {
            "running": self.is_running,
            "monitored_pages": len(self._monitored_pages),
            "captions_enabled_pages": len(self._captions_enabled_pages),
            "profiles": {
                name: {
                    "connected": profile.connected,
                    "has_teams_tab": profile.teams_page is not None,
                    "captions_active": (
                        id(profile.teams_page) in self._captions_enabled_pages
                        if profile.teams_page else False
                    ),
                    "port": profile.cdp_port
                }
                for name, profile in self.profiles.items()
            }
        }


def main():
    """Test the caption monitor"""
    import signal

    monitor = TeamsCaptionMonitor()

    def on_caption(segment: CaptionSegment):
        print(f"\n[{segment.profile}] {segment.speaker}: {segment.text}")

    def on_connection(profile: str, connected: bool):
        status = "connected" if connected else "disconnected"
        print(f"[{profile}] Browser {status}")

    monitor.on_caption(on_caption)
    monitor.on_connection_change(on_connection)

    def signal_handler(sig, frame):
        print("\nStopping...")
        monitor.stop()
        exit(0)

    signal.signal(signal.SIGINT, signal_handler)

    print("Starting Teams Caption Monitor...")
    print("Make sure Chrome is running with remote debugging enabled:")
    print("  ECS:    --remote-debugging-port=9222")
    print("  Workspace: --remote-debugging-port=9222")
    print()

    monitor.start()

    # Keep running
    while True:
        time.sleep(1)


if __name__ == "__main__":
    main()
