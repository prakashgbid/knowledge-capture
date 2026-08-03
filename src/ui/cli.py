#!/usr/bin/env /usr/bin/python3
"""
Personal Knowledge Assistant - CLI Interface
Unified command center for meeting capture and analysis
"""

import os
import sys
import argparse

# Add src to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def cmd_extract(args):
    """Extract tasks and decisions"""
    from llm.extractors import MeetingExtractor

    extractor = MeetingExtractor(model=args.model)

    if args.session:
        extractor.process_transcript(args.session)
    elif args.all:
        transcripts = extractor.list_transcripts()
        pending = [t for t in transcripts if not t["extracted"]]
        print(f"Processing {len(pending)} transcripts...")
        for t in pending:
            try:
                extractor.process_transcript(t["name"])
            except Exception as e:
                print(f"Error: {e}")
    else:
        # List transcripts
        transcripts = extractor.list_transcripts()
        if transcripts:
            print("\nTranscripts:")
            print("-" * 60)
            for t in transcripts:
                status = "[extracted]" if t["extracted"] else "[pending]"
                print(f"  {t['name']} {status}")
        else:
            print("No transcripts found")


def cmd_process(args):
    """Process a captured caption transcript: extract + index + import tasks.

    (Audio transcription step removed - captions are already text.)
    """
    from llm.extractors import MeetingExtractor
    from knowledge.vectorstore import KnowledgeBase
    from tasks.task_store import TaskStore

    session = args.session

    print(f"\nProcessing session: {session}")
    print("=" * 60)

    # Step 1: Extract
    print("\n[1/3] Extracting tasks and decisions...")
    extractor = MeetingExtractor()
    try:
        extractor.process_transcript(session)
    except Exception as e:
        print(f"Extraction failed: {e}")
        return

    # Step 2: Index
    print("\n[2/3] Indexing to knowledge base...")
    kb = KnowledgeBase()
    try:
        kb.add_transcript(session)
        kb.add_extraction(session)
    except Exception as e:
        print(f"Indexing failed: {e}")

    # Step 3: Import tasks
    print("\n[3/3] Importing tasks...")
    store = TaskStore()
    try:
        count = store.import_from_extraction(session)
        print(f"Imported {count} tasks")
    except Exception as e:
        print(f"Task import failed: {e}")

    print("\n" + "=" * 60)
    print("Processing complete!")


def cmd_ask(args):
    """Ask a question (RAG)"""
    from knowledge.vectorstore import KnowledgeBase

    kb = KnowledgeBase()
    answer = kb.ask(args.question)

    print(f"\nQuestion: {args.question}")
    print("-" * 60)
    print(f"\n{answer}")


def cmd_search(args):
    """Search knowledge base"""
    from knowledge.vectorstore import KnowledgeBase

    kb = KnowledgeBase()
    results = kb.search(args.query, n_results=args.limit)

    print(f"\nSearch: '{args.query}'")
    print("-" * 60)

    if not results["documents"][0]:
        print("No results found")
        return

    for i, (doc, meta) in enumerate(zip(results["documents"][0], results["metadatas"][0])):
        print(f"\n{i+1}. [{meta.get('type', '')}] {meta.get('session_id', '')}")
        print(f"   {doc[:150]}...")


def cmd_tasks(args):
    """Manage tasks"""
    from tasks.task_store import TaskStore

    store = TaskStore()

    if args.complete:
        if store.complete_task(args.complete):
            print(f"Task {args.complete} completed")
        else:
            print(f"Task {args.complete} not found")
        return

    if args.export:
        if args.export == "csv":
            path = store.export_csv()
        else:
            path = store.export_json()
        print(f"Exported to: {path}")
        return

    if args.stats:
        stats = store.get_stats()
        print(f"\nTask Statistics:")
        print(f"  Pending: {stats['pending']}")
        print(f"  Completed: {stats['completed']}")
        print(f"  Total: {stats['total']}")
        if stats["by_person"]:
            print("\n  By Person:")
            for p in stats["by_person"]:
                print(f"    {p['who']}: {p['count']}")
        return

    # List tasks
    status = None if args.all else "pending"
    tasks = store.get_tasks(status=status, who=args.who)

    if not tasks:
        print("No tasks found")
        return

    print(f"\nTasks ({len(tasks)}):")
    print("-" * 60)
    for t in tasks:
        icon = "x" if t["status"] == "completed" else " "
        print(f"[{icon}] {t['id']}. {t['who']}: {t['task']}")
        if t["due"] and t["due"] not in ["No deadline", ""]:
            print(f"      Due: {t['due']}")


def cmd_status(args):
    """Show system status"""
    from knowledge.vectorstore import KnowledgeBase
    from tasks.task_store import TaskStore
    # Audio transcription removed - caption-only mode
    # from audio.transcribe import Transcriber
    from daemon.orchestrator import get_daemon_status
    from storage.transcript_store import LiveTranscriptStore

    print("\nPersonal Knowledge Assistant - Status")
    print("=" * 60)

    # Daemon status
    daemon_status = get_daemon_status()
    if daemon_status["running"]:
        print(f"\nDaemon: RUNNING (PID: {daemon_status['pid']})")
    else:
        print("\nDaemon: NOT RUNNING")

    # Live sessions
    live_store = LiveTranscriptStore()
    live_sessions = live_store.list_sessions()
    print(f"Live Transcripts: {len(live_sessions)} sessions")

    # Batch recordings removed - caption-only mode
    # transcriber = Transcriber()
    # sessions = transcriber.list_sessions()
    # transcribed = sum(1 for s in sessions if s["transcribed"])
    # print(f"Batch Recordings: {len(sessions)} sessions ({transcribed} transcribed)")

    # Knowledge base
    kb = KnowledgeBase()
    kb_stats = kb.get_stats()
    print(f"Knowledge Base: {kb_stats['total_documents']} documents indexed")

    # Tasks
    store = TaskStore()
    task_stats = store.get_stats()
    print(f"Tasks: {task_stats['pending']} pending, {task_stats['completed']} completed")

    print()


# ==================== NEW COMMANDS ====================

def cmd_daemon(args):
    """Control the PKA daemon"""
    from daemon.orchestrator import PKADaemon, get_daemon_status
    import signal
    import os

    if args.action == "status":
        status = get_daemon_status()
        if status["running"]:
            print(f"PKA Daemon is RUNNING (PID: {status['pid']})")
        else:
            print("PKA Daemon is NOT RUNNING")
        return

    if args.action == "stop":
        status = get_daemon_status()
        if status["running"]:
            print(f"Stopping PKA Daemon (PID: {status['pid']})...")
            os.kill(status["pid"], signal.SIGTERM)
            import time
            time.sleep(1)
            print("Stopped")
        else:
            print("PKA Daemon is not running")
        return

    if args.action == "start":
        status = get_daemon_status()
        if status["running"]:
            print(f"PKA Daemon is already running (PID: {status['pid']})")
            return

        daemon = PKADaemon(
            enable_speaker_id=not args.no_speaker_id
        )
        daemon.run_forever()


def cmd_live(args):
    """View live transcription"""
    from storage.transcript_store import LiveTranscriptStore
    from daemon.orchestrator import get_daemon_status
    import time

    status = get_daemon_status()
    if not status["running"]:
        print("PKA Daemon is not running. Start it with: pka daemon start")
        return

    store = LiveTranscriptStore()

    if args.follow:
        print("Following live transcription (Ctrl+C to stop)...")
        print("-" * 60)
        last_segment = 0
        try:
            while True:
                state = store.get_current_state()
                if state:
                    segments = state.get("segment_count", 0)
                    if segments > last_segment:
                        # Show new segments
                        last_seg = state.get("last_segment")
                        if last_seg:
                            speaker = last_seg.get("speaker", "")
                            text = last_seg.get("text", "")
                            print(f"[{speaker}] {text}")
                        last_segment = segments
                time.sleep(0.5)
        except KeyboardInterrupt:
            print("\nStopped")
    else:
        state = store.get_current_state()
        if state:
            print(f"\nLive Session: {state['session_id']}")
            print(f"Duration: {state['duration_seconds']:.0f}s")
            print(f"Segments: {state['segment_count']}")
            print(f"Speakers: {state['speaker_count']}")
            print(f"Words: {state['word_count']}")
        else:
            print("No active live session")


def cmd_sessions(args):
    """View live transcript sessions"""
    from storage.transcript_store import LiveTranscriptStore

    store = LiveTranscriptStore()

    if args.session_id:
        session = store.get_session(args.session_id)
        if session:
            print(f"\nSession: {session['session_id']}")
            print(f"Date: {session['date']}")
            print(f"Duration: {session['duration_seconds']}s")
            print(f"Speakers: {session['speaker_count']}")
            print(f"Words: {session['word_count']}")
            print("-" * 60)

            # Show segments
            for seg in session.get('segments', [])[:20]:
                offset = seg.get('offset_seconds', 0)
                speaker = seg.get('speaker', '')
                text = seg.get('text', '')
                print(f"[{offset:.1f}s] {speaker}: {text}")

            if len(session.get('segments', [])) > 20:
                print(f"... and {len(session['segments']) - 20} more segments")
        else:
            print(f"Session not found: {args.session_id}")
        return

    # List sessions
    sessions = store.list_sessions()
    if sessions:
        print("\nLive Transcript Sessions:")
        print("-" * 70)
        for s in sessions:
            duration = f"{s['duration_seconds']:.0f}s" if s['duration_seconds'] else "?"
            print(f"  {s['session_id']}: {duration}, {s['speaker_count']} speakers, {s['word_count']} words")
    else:
        print("No live sessions found")


# ==================== CHIEF OF STAFF COMMANDS ====================

def cmd_serve(args):
    """Start the Chief of Staff web server"""
    print("=" * 60)
    print("PKA Chief of Staff - Web Server")
    print("=" * 60)
    print("All data processing is LOCAL - no cloud dependencies")
    print(f"Starting server at http://localhost:{args.port}")
    print("Press Ctrl+C to stop")
    print("=" * 60)

    from app.main import run_server
    run_server(host=args.host, port=args.port)


def cmd_chat(args):
    """Interactive AI chat"""
    from app.chat import LocalAIChat

    if args.question:
        # Single question mode
        chat = LocalAIChat()
        response = chat.ask(args.question)
        print(response)
    else:
        # Interactive mode
        chat = LocalAIChat()
        chat.interactive_session()


def cmd_briefing(args):
    """Generate executive briefing"""
    from briefing.generator import BriefingGenerator

    generator = BriefingGenerator()

    if args.person:
        result = generator.generate_person_briefing(args.person)
        if "error" in result:
            print(f"Error: {result['error']}")
        else:
            print(f"\n=== Briefing for {args.person} ===\n")
            if result.get("analysis"):
                print(result["analysis"])
            print(f"\nOpen concerns: {len(result.get('open_concerns', []))}")
    else:
        briefing = generator.generate_daily_briefing()
        print(briefing.to_text())


def cmd_alerts(args):
    """View and manage alerts"""
    from storage.insights_db import get_db
    from alerts.alert_engine import AlertEngine

    db = get_db()
    engine = AlertEngine(db)

    if args.check:
        # Run alert checks
        new_alerts = engine.check_all()
        if new_alerts:
            print(f"Found {len(new_alerts)} new alert(s):")
            for alert in new_alerts:
                print(f"  [{alert.severity}/5] {alert.title}")
        else:
            print("No new alerts")
        return

    if args.ack:
        db.acknowledge_alert(args.ack)
        print(f"Alert {args.ack} acknowledged")
        return

    if args.resolve:
        db.resolve_alert(args.resolve)
        print(f"Alert {args.resolve} resolved")
        return

    # List active alerts
    alerts = db.get_active_alerts()
    if alerts:
        print(f"\nActive Alerts ({len(alerts)}):")
        print("-" * 60)
        for alert in alerts:
            print(f"  [{alert['severity']}/5] {alert['title']}")
            if alert.get('content'):
                print(f"         {alert['content'][:60]}...")
            print()
    else:
        print("No active alerts")


def cmd_sentiment(args):
    """View sentiment analysis"""
    from storage.insights_db import get_db

    db = get_db()

    if args.person:
        # Person-specific sentiment
        insights = db.get_insights_by_person(args.person, limit=30)
        concerns = db.get_concerns_by_person(args.person, limit=10)

        print(f"\n=== Sentiment for {args.person} ===\n")

        # Group by category
        by_category = {}
        for i in insights:
            cat = i['category']
            by_category[cat] = by_category.get(cat, 0) + 1

        print("Message breakdown:")
        for cat, count in sorted(by_category.items(), key=lambda x: -x[1]):
            print(f"  {cat}: {count}")

        if concerns:
            print(f"\nOpen concerns ({len(concerns)}):")
            for c in concerns[:5]:
                print(f"  - {c['content'][:80]}...")
    else:
        # Overall sentiment
        summary = db.get_sentiment_summary(days=args.days)

        print(f"\n=== Sentiment Overview (Last {args.days} days) ===\n")

        by_category = summary.get('by_category', {})
        if by_category:
            print("By category:")
            for cat, count in sorted(by_category.items(), key=lambda x: -x[1]):
                print(f"  {cat}: {count}")

        by_person = summary.get('by_person', {})
        if by_person:
            print("\nBy person:")
            for person, cats in list(by_person.items())[:10]:
                total = sum(cats.values())
                concerns = cats.get('concern', 0) + cats.get('frustration', 0)
                print(f"  {person}: {total} messages ({concerns} concerns)")


def cmd_analyze(args):
    """Analyze messages for sentiment"""
    from analysis.sentiment_classifier import SentimentClassifier
    from storage.insights_db import get_db

    classifier = SentimentClassifier()
    db = get_db()

    if args.text:
        # Analyze single text
        result = classifier.classify(args.text, args.sender or "Unknown")
        print(f"\nCategory: {result.category}")
        print(f"Confidence: {result.confidence:.2f}")
        print(f"Urgency: {result.urgency}/5")
        return

    if args.sync:
        # Analyze messages from knowledge base
        from knowledge.vectorstore import KnowledgeBase

        kb = KnowledgeBase()
        print("Analyzing messages from knowledge base...")

        # Get recent messages from ChromaDB
        results = kb.search("", n_results=100)

        messages = []
        if results.get("documents"):
            for i, doc in enumerate(results["documents"][0]):
                meta = results["metadatas"][0][i] if results.get("metadatas") else {}
                messages.append({
                    "text": doc[:500],
                    "sender": meta.get("sender", "Unknown"),
                    "source_type": meta.get("type", "chat"),
                    "source_id": meta.get("id", "")
                })

        if messages:
            count = classifier.analyze_and_store(messages, use_llm=not args.fast)
            print(f"Analyzed and stored {count} messages")
        else:
            print("No messages to analyze")
        return

    print("Use --text 'message' to analyze a message")
    print("Use --sync to analyze messages from knowledge base")


def cmd_followups(args):
    """View follow-up items"""
    from storage.insights_db import get_db

    db = get_db()

    if args.complete:
        db.complete_followup(args.complete)
        print(f"Follow-up {args.complete} completed")
        return

    followups = db.get_pending_followups()

    if followups:
        print(f"\nPending Follow-ups ({len(followups)}):")
        print("-" * 60)
        for f in followups:
            overdue = "[OVERDUE] " if f.get('is_overdue') else ""
            priority = f"[P{f['priority']}] " if f.get('priority', 2) != 2 else ""
            print(f"  {f['id']}. {overdue}{priority}{f['person']}: {f['topic']}")
    else:
        print("No pending follow-ups")


def cmd_people(args):
    """View team member information"""
    from storage.insights_db import get_db

    db = get_db()

    if args.name:
        person = db.get_person(args.name)
        if not person:
            print(f"Person not found: {args.name}")
            return

        insights = db.get_insights_by_person(args.name, limit=20)
        concerns = db.get_concerns_by_person(args.name, limit=10)

        print(f"\n=== {args.name} ===")
        print(f"Role: {person.get('role', 'Unknown')}")
        print(f"Sentiment trend: {person.get('sentiment_trend', 'stable')}")
        print(f"Last interaction: {person.get('last_interaction', 'Unknown')}")
        print(f"\nOpen concerns: {len(concerns)}")
        print(f"Recent insights: {len(insights)}")

        if concerns:
            print("\nConcerns:")
            for c in concerns[:5]:
                print(f"  - {c['content'][:60]}...")
    else:
        people = db.get_all_people()
        if people:
            print(f"\nTeam ({len(people)} people):")
            print("-" * 60)
            for p in people:
                concerns = p.get('open_concerns', 0)
                questions = p.get('open_questions', 0)
                status = ""
                if concerns > 0:
                    status = f" ({concerns} concerns)"
                print(f"  {p['name']}{status}")
        else:
            print("No team members in database")


def main():
    parser = argparse.ArgumentParser(
        prog="pka",
        description="Personal Knowledge Assistant - Meeting capture and analysis"
    )
    subparsers = parser.add_subparsers(dest="command", help="Commands")

    # Extract
    p_extract = subparsers.add_parser("extract", help="Extract tasks/decisions")
    p_extract.add_argument("--session", help="Session to process")
    p_extract.add_argument("--all", action="store_true", help="Process all pending")
    p_extract.add_argument("--model", default="llama3:8b", help="LLM model")
    p_extract.set_defaults(func=cmd_extract)

    # Process (pipeline: extract + index + tasks)
    p_process = subparsers.add_parser("process", help="Pipeline: extract + index + import tasks")
    p_process.add_argument("session", help="Session name to process")
    p_process.set_defaults(func=cmd_process)

    # Ask (RAG)
    p_ask = subparsers.add_parser("ask", help="Ask a question about meetings")
    p_ask.add_argument("question", help="Question to ask")
    p_ask.set_defaults(func=cmd_ask)

    # Search
    p_search = subparsers.add_parser("search", help="Search knowledge base")
    p_search.add_argument("query", help="Search query")
    p_search.add_argument("--limit", type=int, default=5, help="Max results")
    p_search.set_defaults(func=cmd_search)

    # Tasks
    p_tasks = subparsers.add_parser("tasks", help="View and manage tasks")
    p_tasks.add_argument("--all", action="store_true", help="Include completed")
    p_tasks.add_argument("--who", help="Filter by person")
    p_tasks.add_argument("--complete", type=int, help="Complete task ID")
    p_tasks.add_argument("--export", choices=["csv", "json"], help="Export tasks")
    p_tasks.add_argument("--stats", action="store_true", help="Show statistics")
    p_tasks.set_defaults(func=cmd_tasks)

    # Status
    p_status = subparsers.add_parser("status", help="Show system status")
    p_status.set_defaults(func=cmd_status)

    # Daemon control
    p_daemon = subparsers.add_parser("daemon", help="Control PKA daemon")
    p_daemon.add_argument("action", choices=["start", "stop", "status"],
                         help="Daemon action")
    p_daemon.add_argument("--no-speaker-id", action="store_true",
                         help="Disable speaker identification")
    p_daemon.set_defaults(func=cmd_daemon)

    # Live view
    p_live = subparsers.add_parser("live", help="View live transcription")
    p_live.add_argument("--follow", "-f", action="store_true",
                       help="Continuously follow live transcription")
    p_live.set_defaults(func=cmd_live)

    # Sessions
    p_sessions = subparsers.add_parser("sessions", help="View live transcript sessions")
    p_sessions.add_argument("session_id", nargs="?", help="Session ID to view")
    p_sessions.set_defaults(func=cmd_sessions)


    # ==================== CHIEF OF STAFF COMMANDS ====================

    # Web server
    p_serve = subparsers.add_parser("serve", help="Start Chief of Staff web UI")
    p_serve.add_argument("--host", default="127.0.0.1", help="Host to bind to")
    p_serve.add_argument("--port", type=int, default=8080, help="Port to listen on")
    p_serve.set_defaults(func=cmd_serve)

    # Interactive chat
    p_chat = subparsers.add_parser("chat", help="Chat with local AI")
    p_chat.add_argument("question", nargs="?", help="Question to ask (or omit for interactive mode)")
    p_chat.set_defaults(func=cmd_chat)

    # Briefing
    p_brief = subparsers.add_parser("briefing", help="Generate executive briefing")
    p_brief.add_argument("--person", help="Generate briefing for specific person")
    p_brief.set_defaults(func=cmd_briefing)

    # Alerts
    p_alerts = subparsers.add_parser("alerts", help="View and manage alerts")
    p_alerts.add_argument("--check", action="store_true", help="Check for new alerts")
    p_alerts.add_argument("--ack", type=int, help="Acknowledge alert by ID")
    p_alerts.add_argument("--resolve", type=int, help="Resolve alert by ID")
    p_alerts.set_defaults(func=cmd_alerts)

    # Sentiment
    p_sentiment = subparsers.add_parser("sentiment", help="View sentiment analysis")
    p_sentiment.add_argument("--person", help="View sentiment for specific person")
    p_sentiment.add_argument("--days", type=int, default=7, help="Number of days to analyze")
    p_sentiment.set_defaults(func=cmd_sentiment)

    # Analyze
    p_analyze = subparsers.add_parser("analyze", help="Analyze messages for sentiment")
    p_analyze.add_argument("--text", help="Text to analyze")
    p_analyze.add_argument("--sender", help="Sender name (for --text)")
    p_analyze.add_argument("--sync", action="store_true", help="Analyze messages from knowledge base")
    p_analyze.add_argument("--fast", action="store_true", help="Use pattern matching only (no LLM)")
    p_analyze.set_defaults(func=cmd_analyze)

    # Follow-ups
    p_followups = subparsers.add_parser("followups", help="View follow-up items")
    p_followups.add_argument("--complete", type=int, help="Mark follow-up as complete")
    p_followups.set_defaults(func=cmd_followups)

    # People
    p_people = subparsers.add_parser("people", help="View team member information")
    p_people.add_argument("name", nargs="?", help="Person name to view details")
    p_people.set_defaults(func=cmd_people)

    args = parser.parse_args()

    if args.command is None:
        parser.print_help()
        return

    args.func(args)


if __name__ == "__main__":
    main()
