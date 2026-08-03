#!/usr/bin/env /usr/bin/python3
"""
Meeting Extractors for Personal Knowledge Assistant
Extracts tasks, decisions, and summaries from transcripts using local LLM
"""

import os
import sys
import json
import argparse
import datetime

# Add parent to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from llm.ollama_client import OllamaClient

# Paths — local runtime path (never ~/Documents / OneDrive)
BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROMPTS_DIR = os.path.join(BASE_DIR, "config/prompts")
TRANSCRIPTS_DIR = os.path.join(BASE_DIR, "data/transcripts")
LIVE_TRANSCRIPTS_DIR = os.path.join(BASE_DIR, "data/live_transcripts")
EXTRACTIONS_DIR = os.path.join(BASE_DIR, "data/extractions")


class MeetingExtractor:
    """Extracts structured information from meeting transcripts"""

    def __init__(self, model="llama3:8b"):
        self.client = OllamaClient(model=model)
        self.prompts = self._load_prompts()

        # Ensure output directory exists
        os.makedirs(EXTRACTIONS_DIR, exist_ok=True)

    def _load_prompts(self):
        """Load prompt templates"""
        prompts = {}
        prompt_files = {
            "tasks": "task_extraction.txt",
            "decisions": "decision_extraction.txt",
            "summary": "meeting_summary.txt"
        }

        for key, filename in prompt_files.items():
            filepath = os.path.join(PROMPTS_DIR, filename)
            if os.path.exists(filepath):
                with open(filepath, "r") as f:
                    prompts[key] = f.read()
            else:
                print(f"Warning: Prompt file not found: {filepath}")

        return prompts

    def _parse_json_response(self, response):
        """Parse JSON from LLM response, handling potential formatting issues"""
        # Try direct parsing
        try:
            return json.loads(response)
        except json.JSONDecodeError:
            pass

        # Try to extract JSON from markdown code blocks
        if "```json" in response:
            start = response.find("```json") + 7
            end = response.find("```", start)
            if end > start:
                try:
                    return json.loads(response[start:end].strip())
                except:
                    pass

        # Try to find JSON array or object
        for start_char, end_char in [("[", "]"), ("{", "}")]:
            start = response.find(start_char)
            end = response.rfind(end_char)
            if start != -1 and end > start:
                try:
                    return json.loads(response[start:end+1])
                except:
                    pass

        # Return empty result
        return [] if "[" in response else {}

    def extract_tasks(self, transcript_text):
        """Extract action items from transcript"""
        if "tasks" not in self.prompts:
            raise ValueError("Task extraction prompt not found")

        prompt = self.prompts["tasks"].format(transcript=transcript_text)
        response = self.client.generate(prompt, temperature=0.2)

        return self._parse_json_response(response)

    def extract_decisions(self, transcript_text):
        """Extract decisions from transcript"""
        if "decisions" not in self.prompts:
            raise ValueError("Decision extraction prompt not found")

        prompt = self.prompts["decisions"].format(transcript=transcript_text)
        response = self.client.generate(prompt, temperature=0.2)

        return self._parse_json_response(response)

    def extract_summary(self, transcript_text):
        """Generate meeting summary"""
        if "summary" not in self.prompts:
            raise ValueError("Summary prompt not found")

        prompt = self.prompts["summary"].format(transcript=transcript_text)
        response = self.client.generate(prompt, temperature=0.3)

        return self._parse_json_response(response)

    def process_transcript(self, session_name):
        """Process a transcript and extract all information"""
        # Check both transcripts directories
        transcript_file = os.path.join(TRANSCRIPTS_DIR, f"{session_name}.json")
        if not os.path.exists(transcript_file):
            transcript_file = os.path.join(LIVE_TRANSCRIPTS_DIR, f"{session_name}.json")

        if not os.path.exists(transcript_file):
            raise FileNotFoundError(f"Transcript not found in transcripts or live_transcripts: {session_name}")

        # Load transcript
        with open(transcript_file, "r") as f:
            transcript_data = json.load(f)

        transcript_text = transcript_data.get("full_text", "")

        if not transcript_text.strip():
            print(f"Warning: Transcript is empty for {session_name}")
            return None

        print(f"\nProcessing: {session_name}")
        print(f"Transcript length: {len(transcript_text)} chars")
        print("-" * 60)

        # Extract all information
        print("Extracting action items...")
        tasks = self.extract_tasks(transcript_text)
        print(f"  Found {len(tasks) if isinstance(tasks, list) else 0} action items")

        print("Extracting decisions...")
        decisions = self.extract_decisions(transcript_text)
        print(f"  Found {len(decisions) if isinstance(decisions, list) else 0} decisions")

        print("Generating summary...")
        summary = self.extract_summary(transcript_text)
        print("  Summary generated")

        # Build extraction result
        extraction = {
            "session_id": session_name,
            "date": transcript_data.get("date"),
            "extracted_at": datetime.datetime.now().isoformat(),
            "transcript_length": len(transcript_text),
            "tasks": tasks if isinstance(tasks, list) else [],
            "decisions": decisions if isinstance(decisions, list) else [],
            "summary": summary if isinstance(summary, dict) else {}
        }

        # Save extraction
        output_file = os.path.join(EXTRACTIONS_DIR, f"{session_name}.json")
        with open(output_file, "w") as f:
            json.dump(extraction, f, indent=2)

        print("-" * 60)
        print(f"Extraction saved: {output_file}")

        return extraction

    def list_transcripts(self):
        """List available transcripts"""
        if not os.path.isdir(TRANSCRIPTS_DIR):
            return []

        transcripts = []
        for filename in sorted(os.listdir(TRANSCRIPTS_DIR)):
            if filename.endswith(".json"):
                session_name = filename[:-5]
                extraction_file = os.path.join(EXTRACTIONS_DIR, filename)
                extracted = os.path.exists(extraction_file)
                transcripts.append({
                    "name": session_name,
                    "extracted": extracted
                })
        return transcripts


def main():
    """CLI interface for extraction"""
    parser = argparse.ArgumentParser(description="Extract information from transcripts")
    parser.add_argument("--list", action="store_true", help="List available transcripts")
    parser.add_argument("--session", help="Session name to process")
    parser.add_argument("--all", action="store_true", help="Process all unprocessed transcripts")
    parser.add_argument("--model", default="llama3:8b", help="Ollama model to use")

    args = parser.parse_args()

    extractor = MeetingExtractor(model=args.model)

    if args.list:
        transcripts = extractor.list_transcripts()
        if not transcripts:
            print("No transcripts found")
            return

        print("\nTranscripts:")
        print("-" * 60)
        for t in transcripts:
            status = "[extracted]" if t["extracted"] else "[pending]"
            print(f"  {t['name']} {status}")
        print()
        return

    if args.session:
        extractor.process_transcript(args.session)
        return

    if args.all:
        transcripts = extractor.list_transcripts()
        pending = [t for t in transcripts if not t["extracted"]]

        if not pending:
            print("No unprocessed transcripts found")
            return

        print(f"Found {len(pending)} transcripts to process")
        for t in pending:
            try:
                extractor.process_transcript(t["name"])
            except Exception as e:
                print(f"Error processing {t['name']}: {e}")
        return

    parser.print_help()


if __name__ == "__main__":
    main()
