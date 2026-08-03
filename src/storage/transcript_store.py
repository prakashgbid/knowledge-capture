#!/usr/bin/env /usr/bin/python3
"""
Transcript Storage for Personal Knowledge Assistant
Stores live transcription segments (no audio files)
"""

import os
import json
from datetime import datetime
from typing import List, Optional, Dict
from pathlib import Path

# Configuration — resolve BASE_DIR from this file's location so data stays with
# the runtime (local, e.g. ~/pka). NEVER hardcode ~/Documents (OneDrive-synced).
BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TRANSCRIPTS_DIR = os.path.join(BASE_DIR, "data/live_transcripts")

import re as _re

_GENERIC_TITLE_TOKENS = {"chat", "calendar", "microsoft teams", "activity",
                         "microsoft te", "", "teams"}


def clean_meeting_title(raw: str) -> str:
    """Turn a raw Teams tab title into a clean meeting/call name.
    "(50) Chat | Disha Patel | Microsoft Teams" -> "Disha Patel"
    "(45) Calendar | ECS | Pod Mango | Weekly Backlog" -> "ECS / Pod Mango / Weekly Backlog"
    """
    if not raw:
        return ""
    t = _re.sub(r"^\(\d+\)\s*", "", str(raw)).strip()          # drop unread "(50) "
    parts = [p.strip() for p in t.split("|")]
    keep = [p for p in parts if p and p.lower() not in _GENERIC_TITLE_TOKENS
            and not p.lower().startswith("microsoft te")]
    return " / ".join(keep)[:140]


class LiveTranscriptStore:
    """
    Stores live transcription sessions as JSON files.

    Each session is stored as a single JSON file with:
    - Session metadata (start/end time, duration, speaker count)
    - List of timestamped segments with speaker attribution
    - Full text concatenation
    """

    def __init__(self, transcripts_dir: str = TRANSCRIPTS_DIR):
        self.transcripts_dir = transcripts_dir
        os.makedirs(self.transcripts_dir, exist_ok=True)

        self.current_session: Optional[str] = None
        self.session_data: Optional[dict] = None

    def start_session(self, session_id: Optional[str] = None,
                      meeting_title: str = "") -> str:
        """
        Start a new transcription session.

        Args:
            session_id: Optional custom session ID
            meeting_title: Human meeting/call name (from the Teams tab title) —
                contextual signal so the transcript is "the X meeting", not a date.

        Returns:
            Session ID
        """
        if session_id is None:
            timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            session_id = f"live_{timestamp}"

        self.current_session = session_id
        self.session_data = {
            "session_id": session_id,
            "date": datetime.now().strftime("%Y-%m-%d"),
            "meeting_title": clean_meeting_title(meeting_title),
            "start_time": datetime.now().isoformat(),
            "end_time": None,
            "duration_seconds": 0,
            "speaker_count": 0,
            "word_count": 0,
            "segments": [],
            "speakers": set(),  # Will be converted to list on save
            "full_text": ""
        }

        print(f"[TranscriptStore] Started session: {session_id} "
              f"(title: {self.session_data['meeting_title'] or '—'})")
        return session_id

    def set_meeting_title(self, title: str, force: bool = False):
        """Update the meeting title mid-session.

        Default: only FILL an empty title (don't churn). force=True REPLACES the
        title when the live meeting genuinely changes (the captioning tab moved to
        a different meeting), so back-to-back meetings don't keep a stale title."""
        if self.session_data is not None and title:
            t = clean_meeting_title(title)
            if t and (force or not self.session_data.get("meeting_title")):
                self.session_data["meeting_title"] = t

    def add_segment(
        self,
        text: str,
        speaker: str = "Unknown",
        timestamp: Optional[datetime] = None,
        confidence: float = 0.0,
        words: Optional[List[dict]] = None
    ):
        """
        Add a transcription segment to the current session.

        Args:
            text: Transcribed text
            speaker: Speaker name or ID
            timestamp: Segment timestamp (defaults to now)
            confidence: Speaker identification confidence
            words: Optional word-level timing data
        """
        if self.session_data is None:
            print("[TranscriptStore] No active session")
            return

        if not text.strip():
            return

        if timestamp is None:
            timestamp = datetime.now()

        # Calculate offset from session start
        start_time = datetime.fromisoformat(self.session_data["start_time"])
        offset = (timestamp - start_time).total_seconds()

        segment = {
            "time": timestamp.isoformat(),
            "offset_seconds": round(offset, 2),
            "speaker": speaker,
            "speaker_confidence": round(confidence, 2),
            "text": text.strip()
        }

        if words:
            segment["words"] = words

        self.session_data["segments"].append(segment)
        self.session_data["speakers"].add(speaker)
        self.session_data["word_count"] += len(text.split())

        # Update full text
        speaker_prefix = f"{speaker}: " if speaker != "Unknown" else ""
        self.session_data["full_text"] += f"{speaker_prefix}{text.strip()}\n"

    def save_checkpoint(self) -> Optional[str]:
        """
        Save current session state to disk without ending the session.
        Useful for crash recovery - saves incrementally during long meetings.

        Returns:
            Path to saved transcript file, or None if no session
        """
        if self.session_data is None:
            return None

        # Calculate current duration
        start_time = datetime.fromisoformat(self.session_data["start_time"])
        duration = (datetime.now() - start_time).total_seconds()

        # Create a copy for saving (don't modify the active session)
        save_data = self.session_data.copy()
        save_data["end_time"] = datetime.now().isoformat()
        save_data["duration_seconds"] = round(duration, 1)
        save_data["speaker_count"] = len(self.session_data["speakers"])
        save_data["speakers"] = list(self.session_data["speakers"])

        # Save to file
        filepath = os.path.join(
            self.transcripts_dir,
            f"{self.current_session}.json"
        )

        with open(filepath, "w") as f:
            json.dump(save_data, f, indent=2)

        return filepath

    def end_session(self) -> Optional[str]:
        """
        End the current session and save to disk.

        Returns:
            Path to saved transcript file, or None if no session
        """
        if self.session_data is None:
            return None

        end_time = datetime.now()
        start_time = datetime.fromisoformat(self.session_data["start_time"])

        self.session_data["end_time"] = end_time.isoformat()
        self.session_data["duration_seconds"] = round(
            (end_time - start_time).total_seconds(), 1
        )
        self.session_data["speaker_count"] = len(self.session_data["speakers"])
        self.session_data["speakers"] = list(self.session_data["speakers"])

        # Save to file
        filepath = os.path.join(
            self.transcripts_dir,
            f"{self.current_session}.json"
        )

        with open(filepath, "w") as f:
            json.dump(self.session_data, f, indent=2)

        print(f"[TranscriptStore] Session saved: {filepath}")
        print(f"  Duration: {self.session_data['duration_seconds']}s")
        print(f"  Segments: {len(self.session_data['segments'])}")
        print(f"  Speakers: {self.session_data['speaker_count']}")
        print(f"  Words: {self.session_data['word_count']}")

        session_id = self.current_session
        self.current_session = None
        self.session_data = None

        return filepath

    def get_session(self, session_id: str) -> Optional[dict]:
        """Load a saved session"""
        filepath = os.path.join(self.transcripts_dir, f"{session_id}.json")

        if not os.path.exists(filepath):
            return None

        with open(filepath, "r") as f:
            return json.load(f)

    def list_sessions(self) -> List[dict]:
        """List all saved sessions"""
        sessions = []

        for filename in sorted(os.listdir(self.transcripts_dir), reverse=True):
            if filename.endswith(".json"):
                filepath = os.path.join(self.transcripts_dir, filename)
                try:
                    with open(filepath, "r") as f:
                        data = json.load(f)
                        sessions.append({
                            "session_id": data.get("session_id"),
                            "date": data.get("date"),
                            "duration_seconds": data.get("duration_seconds", 0),
                            "speaker_count": data.get("speaker_count", 0),
                            "word_count": data.get("word_count", 0),
                            "segment_count": len(data.get("segments", []))
                        })
                except:
                    pass

        return sessions

    def delete_session(self, session_id: str) -> bool:
        """Delete a saved session"""
        filepath = os.path.join(self.transcripts_dir, f"{session_id}.json")

        if os.path.exists(filepath):
            os.remove(filepath)
            print(f"[TranscriptStore] Deleted session: {session_id}")
            return True
        return False

    def get_current_state(self) -> Optional[dict]:
        """Get current session state (for live monitoring)"""
        if self.session_data is None:
            return None

        start_time = datetime.fromisoformat(self.session_data["start_time"])
        duration = (datetime.now() - start_time).total_seconds()

        return {
            "session_id": self.current_session,
            "duration_seconds": round(duration, 1),
            "segment_count": len(self.session_data["segments"]),
            "speaker_count": len(self.session_data["speakers"]),
            "word_count": self.session_data["word_count"],
            "last_segment": (
                self.session_data["segments"][-1]
                if self.session_data["segments"] else None
            )
        }


def main():
    """CLI for transcript storage"""
    import argparse

    parser = argparse.ArgumentParser(description="Live Transcript Store")
    parser.add_argument("--list", action="store_true", help="List all sessions")
    parser.add_argument("--show", help="Show specific session")
    parser.add_argument("--delete", help="Delete specific session")

    args = parser.parse_args()

    store = LiveTranscriptStore()

    if args.list:
        sessions = store.list_sessions()
        if sessions:
            print("\nLive Transcript Sessions:")
            print("-" * 70)
            for s in sessions:
                duration = f"{s['duration_seconds']:.0f}s" if s['duration_seconds'] else "?"
                print(f"  {s['session_id']}: {duration}, {s['speaker_count']} speakers, {s['word_count']} words")
        else:
            print("No sessions found")
        return

    if args.show:
        session = store.get_session(args.show)
        if session:
            print(f"\nSession: {session['session_id']}")
            print(f"Date: {session['date']}")
            print(f"Duration: {session['duration_seconds']}s")
            print(f"Speakers: {session['speaker_count']}")
            print("-" * 70)
            for seg in session['segments'][:10]:  # First 10 segments
                print(f"[{seg['offset_seconds']:.1f}s] {seg['speaker']}: {seg['text']}")
            if len(session['segments']) > 10:
                print(f"  ... and {len(session['segments']) - 10} more segments")
        else:
            print(f"Session not found: {args.show}")
        return

    if args.delete:
        if store.delete_session(args.delete):
            print(f"Deleted: {args.delete}")
        else:
            print(f"Session not found: {args.delete}")
        return

    parser.print_help()


if __name__ == "__main__":
    main()
