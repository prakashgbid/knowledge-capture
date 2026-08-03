#!/usr/bin/env python3
"""
FastAPI Backend for PKA Chief of Staff

Runs on localhost:8080 ONLY - no external access.
Provides REST API and WebSocket for the web UI.

All data processing is local - no cloud dependencies.
"""

import sys
import os
import json
import asyncio
import subprocess
import signal
from pathlib import Path
from datetime import datetime
from typing import List, Optional, Dict, Any

# Add project root and src to path
PROJECT_ROOT = Path(__file__).parent.parent.parent
SRC_DIR = PROJECT_ROOT / "src"
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(SRC_DIR))

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Query, File, UploadFile, Form
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse, FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# Initialize FastAPI app
app = FastAPI(
    title="PKA Chief of Staff",
    description="Local AI-powered executive assistant. No data leaves this machine.",
    version="2.0.0",
    docs_url="/docs"
)

# CORS for local development (localhost only)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:8080", "http://127.0.0.1:8080", "http://localhost:3001", "http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Serve static files
STATIC_DIR = Path(__file__).parent / "static"
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# Include dashboard router
try:
    from dashboard.api.dashboard_api import router as dashboard_router
    app.include_router(dashboard_router)
except ImportError as e:
    print(f"Warning: Could not load dashboard router: {e}")

# Lazy-loaded components
_db = None
_classifier = None
_alerts = None
_briefing = None
_chat = None
_tasks_db = None


def get_db():
    global _db
    if _db is None:
        from storage.insights_db import get_db as _get_db
        _db = _get_db()
    return _db


def get_tasks_db():
    global _tasks_db
    if _tasks_db is None:
        from storage.tasks_db import TasksDB
        _tasks_db = TasksDB()
    return _tasks_db


def get_classifier():
    global _classifier
    if _classifier is None:
        from analysis.sentiment_classifier import SentimentClassifier
        _classifier = SentimentClassifier()
    return _classifier


def get_alert_engine():
    global _alerts
    if _alerts is None:
        from alerts.alert_engine import AlertEngine
        _alerts = AlertEngine(get_db())
    return _alerts


def get_briefing_generator():
    global _briefing
    if _briefing is None:
        from briefing.generator import BriefingGenerator
        _briefing = BriefingGenerator(get_db())
    return _briefing


def get_chat():
    global _chat
    if _chat is None:
        from app.chat import LocalAIChat
        _chat = LocalAIChat()
    return _chat


# ========== REQUEST MODELS ==========

class ChatRequest(BaseModel):
    question: str


class ClassifyRequest(BaseModel):
    text: str
    sender: str = "Unknown"


class TaskRequest(BaseModel):
    content: str
    assignee: str = ""
    due_date: str = ""
    priority: int = 1
    source: str = "manual"


class TaskUpdateRequest(BaseModel):
    content: Optional[str] = None
    assignee: Optional[str] = None
    due_date: Optional[str] = None
    priority: Optional[int] = None
    status: Optional[str] = None


class ProfileRequest(BaseModel):
    name: str
    description: str = ""


class AnalyzeRequest(BaseModel):
    messages: List[Dict[str, str]]


# ========== ROUTES ==========

@app.get("/")
async def root():
    """Redirect to dashboard"""
    return RedirectResponse("/static/index.html")


@app.get("/dashboard")
async def chief_of_staff_dashboard():
    """Chief-of-Staff multi-pane dashboard (Daily Briefing · Dev Productivity ·
    Arch & Process · Codebase). Rebuild with scripts/refresh_dashboard.sh."""
    return RedirectResponse("/static/dashboard.html")


@app.get("/health")
async def health():
    """Health check endpoint for launchd KeepAlive"""
    checks = {
        "server": "healthy",
        "timestamp": datetime.now().isoformat()
    }

    # Check Ollama
    try:
        import requests
        r = requests.get("http://localhost:11434/api/tags", timeout=2)
        checks["ollama"] = "healthy" if r.status_code == 200 else "degraded"
    except Exception:
        checks["ollama"] = "unavailable"

    # Check database
    try:
        db = get_db()
        checks["database"] = "healthy"
    except Exception:
        checks["database"] = "error"

    return checks


@app.get("/api/health")
async def api_health():
    """API health check endpoint"""
    return await health()


# ========== SYSTEM STATUS ==========

@app.get("/api/status")
async def get_system_status():
    """Get comprehensive system status"""
    status = {
        "timestamp": datetime.now().isoformat(),
        "components": {}
    }

    # Daemon status
    daemon_pid_file = PROJECT_ROOT / "logs" / "daemon.pid"
    if daemon_pid_file.exists():
        try:
            pid = int(daemon_pid_file.read_text().strip())
            # Check if process is running
            os.kill(pid, 0)
            status["components"]["daemon"] = {"status": "running", "pid": pid}
        except (ProcessLookupError, ValueError):
            status["components"]["daemon"] = {"status": "stopped"}
    else:
        status["components"]["daemon"] = {"status": "stopped"}

    # Ollama status
    try:
        import requests
        r = requests.get("http://localhost:11434/api/tags", timeout=2)
        if r.status_code == 200:
            models = r.json().get("models", [])
            status["components"]["ollama"] = {
                "status": "running",
                "models": [m.get("name") for m in models]
            }
        else:
            status["components"]["ollama"] = {"status": "error"}
    except Exception:
        status["components"]["ollama"] = {"status": "unavailable"}

    # Knowledge base stats
    try:
        chat = get_chat()
        kb_stats = chat.get_kb_stats() if hasattr(chat, 'get_kb_stats') else {}
        status["components"]["knowledge_base"] = {"status": "ready", **kb_stats}
    except Exception:
        status["components"]["knowledge_base"] = {"status": "error"}

    # Database stats
    try:
        db = get_db()
        stats = db.get_stats() if hasattr(db, 'get_stats') else {}
        status["components"]["database"] = {"status": "ready", **stats}
    except Exception:
        status["components"]["database"] = {"status": "error"}

    # Audio status
    live_transcript_file = PROJECT_ROOT / "logs" / "live_transcript.pid"
    if live_transcript_file.exists():
        try:
            pid = int(live_transcript_file.read_text().strip())
            os.kill(pid, 0)
            status["components"]["audio"] = {"status": "capturing", "pid": pid}
        except (ProcessLookupError, ValueError):
            status["components"]["audio"] = {"status": "idle"}
    else:
        status["components"]["audio"] = {"status": "idle"}

    return status


# ========== DAEMON CONTROL ==========

@app.get("/api/daemon/status")
async def get_daemon_status():
    """Get daemon status"""
    pid_file = PROJECT_ROOT / "logs" / "daemon.pid"
    log_file = PROJECT_ROOT / "logs" / "daemon.log"

    status = {
        "running": False,
        "pid": None,
        "uptime": None,
        "recent_logs": []
    }

    if pid_file.exists():
        try:
            pid = int(pid_file.read_text().strip())
            os.kill(pid, 0)  # Check if running
            status["running"] = True
            status["pid"] = pid

            # Get process start time for uptime
            try:
                import psutil
                proc = psutil.Process(pid)
                status["uptime"] = datetime.now().timestamp() - proc.create_time()
            except ImportError:
                pass
        except (ProcessLookupError, ValueError):
            status["running"] = False

    # Get recent logs
    if log_file.exists():
        try:
            lines = log_file.read_text().splitlines()[-20:]
            status["recent_logs"] = lines
        except Exception:
            pass

    return status


@app.post("/api/daemon/start")
async def start_daemon():
    """Start the PKA daemon"""
    pid_file = PROJECT_ROOT / "logs" / "daemon.pid"

    # Check if already running
    if pid_file.exists():
        try:
            pid = int(pid_file.read_text().strip())
            os.kill(pid, 0)
            return {"status": "already_running", "pid": pid}
        except (ProcessLookupError, ValueError):
            pass

    # Start daemon
    try:
        pka_script = PROJECT_ROOT / "pka"
        if pka_script.exists():
            process = subprocess.Popen(
                [sys.executable, str(pka_script), "daemon", "start"],
                cwd=str(PROJECT_ROOT),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True
            )
            await asyncio.sleep(1)  # Give it time to start

            if pid_file.exists():
                pid = int(pid_file.read_text().strip())
                return {"status": "started", "pid": pid}
            return {"status": "starting"}
        else:
            raise HTTPException(status_code=500, detail="PKA script not found")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/daemon/stop")
async def stop_daemon():
    """Stop the PKA daemon"""
    pid_file = PROJECT_ROOT / "logs" / "daemon.pid"

    if not pid_file.exists():
        return {"status": "not_running"}

    try:
        pid = int(pid_file.read_text().strip())
        os.kill(pid, signal.SIGTERM)
        await asyncio.sleep(1)

        # Verify stopped
        try:
            os.kill(pid, 0)
            # Still running, force kill
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

        if pid_file.exists():
            pid_file.unlink()

        return {"status": "stopped"}
    except ProcessLookupError:
        if pid_file.exists():
            pid_file.unlink()
        return {"status": "already_stopped"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/daemon/restart")
async def restart_daemon():
    """Restart the PKA daemon"""
    await stop_daemon()
    await asyncio.sleep(1)
    return await start_daemon()


# ========== AUDIO CONTROL: removed (audio fully retired) ==========

# ========== LIVE TRANSCRIPTION ==========

@app.get("/api/live/status")
async def get_live_status():
    """Get live transcription status"""
    pid_file = PROJECT_ROOT / "logs" / "live_transcript.pid"
    transcript_file = PROJECT_ROOT / "logs" / "live_transcript.txt"

    status = {
        "active": False,
        "pid": None,
        "recent_text": ""
    }

    if pid_file.exists():
        try:
            pid = int(pid_file.read_text().strip())
            os.kill(pid, 0)
            status["active"] = True
            status["pid"] = pid
        except (ProcessLookupError, ValueError):
            pass

    if transcript_file.exists():
        try:
            lines = transcript_file.read_text().splitlines()[-10:]
            status["recent_text"] = "\n".join(lines)
        except Exception:
            pass

    return status


@app.post("/api/live/start")
async def start_live_transcription():
    """Start live transcription"""
    try:
        pka_script = PROJECT_ROOT / "pka"
        process = subprocess.Popen(
            [sys.executable, str(pka_script), "live"],
            cwd=str(PROJECT_ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True
        )
        await asyncio.sleep(1)
        return {"status": "started"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/live/stop")
async def stop_live_transcription():
    """Stop live transcription"""
    pid_file = PROJECT_ROOT / "logs" / "live_transcript.pid"

    if not pid_file.exists():
        return {"status": "not_running"}

    try:
        pid = int(pid_file.read_text().strip())
        os.kill(pid, signal.SIGTERM)
        await asyncio.sleep(0.5)
        return {"status": "stopped"}
    except ProcessLookupError:
        return {"status": "already_stopped"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ========== TRANSCRIPTION ==========

@app.post("/api/transcribe")
async def transcribe_file(file: UploadFile = File(...)):
    """Transcribe an uploaded audio file"""
    try:
        # Save uploaded file
        upload_dir = PROJECT_ROOT / "data" / "uploads"
        upload_dir.mkdir(parents=True, exist_ok=True)

        file_path = upload_dir / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{file.filename}"
        with open(file_path, "wb") as f:
            content = await file.read()
            f.write(content)

        # Run transcription
        pka_script = PROJECT_ROOT / "pka"
        result = subprocess.run(
            [sys.executable, str(pka_script), "transcribe", str(file_path)],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=300  # 5 minute timeout
        )

        # Look for output file
        transcript_file = file_path.with_suffix(".txt")
        if transcript_file.exists():
            transcript = transcript_file.read_text()
        else:
            transcript = result.stdout

        return {
            "status": "completed",
            "filename": file.filename,
            "transcript": transcript
        }
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=504, detail="Transcription timeout")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/sessions")
async def get_sessions():
    """Get list of transcription sessions"""
    sessions_dir = PROJECT_ROOT / "data" / "sessions"
    sessions = []

    if sessions_dir.exists():
        for session_dir in sorted(sessions_dir.iterdir(), reverse=True):
            if session_dir.is_dir():
                metadata_file = session_dir / "metadata.json"
                if metadata_file.exists():
                    try:
                        metadata = json.loads(metadata_file.read_text())
                        sessions.append({
                            "id": session_dir.name,
                            "date": metadata.get("date", session_dir.name),
                            "duration": metadata.get("duration"),
                            "chunks": metadata.get("chunks", 0)
                        })
                    except Exception:
                        sessions.append({
                            "id": session_dir.name,
                            "date": session_dir.name
                        })

    return {"sessions": sessions[:50]}  # Return last 50 sessions


@app.get("/api/sessions/{session_id}")
async def get_session(session_id: str):
    """Get details of a transcription session"""
    session_dir = PROJECT_ROOT / "data" / "sessions" / session_id

    if not session_dir.exists():
        raise HTTPException(status_code=404, detail="Session not found")

    # Load transcript
    transcript_file = session_dir / "transcript.txt"
    transcript = ""
    if transcript_file.exists():
        transcript = transcript_file.read_text()

    # Load metadata
    metadata_file = session_dir / "metadata.json"
    metadata = {}
    if metadata_file.exists():
        metadata = json.loads(metadata_file.read_text())

    # Load insights if available
    insights_file = session_dir / "insights.json"
    insights = []
    if insights_file.exists():
        insights = json.loads(insights_file.read_text())

    return {
        "id": session_id,
        "transcript": transcript,
        "metadata": metadata,
        "insights": insights
    }


# ========== VOICE PROFILES ==========

@app.get("/api/profiles")
async def get_profiles():
    """Get voice profiles"""
    profiles_dir = PROJECT_ROOT / "data" / "profiles"
    profiles = []

    if profiles_dir.exists():
        for profile_file in profiles_dir.glob("*.json"):
            try:
                profile = json.loads(profile_file.read_text())
                profiles.append({
                    "id": profile_file.stem,
                    "name": profile.get("name", profile_file.stem),
                    "description": profile.get("description", ""),
                    "created": profile.get("created")
                })
            except Exception:
                pass

    return {"profiles": profiles}


@app.post("/api/profiles")
async def create_profile(request: ProfileRequest):
    """Create a new voice profile"""
    profiles_dir = PROJECT_ROOT / "data" / "profiles"
    profiles_dir.mkdir(parents=True, exist_ok=True)

    profile_id = request.name.lower().replace(" ", "_")
    profile_file = profiles_dir / f"{profile_id}.json"

    if profile_file.exists():
        raise HTTPException(status_code=400, detail="Profile already exists")

    profile = {
        "name": request.name,
        "description": request.description,
        "created": datetime.now().isoformat()
    }

    profile_file.write_text(json.dumps(profile, indent=2))
    return {"status": "created", "id": profile_id, **profile}


@app.delete("/api/profiles/{profile_id}")
async def delete_profile(profile_id: str):
    """Delete a voice profile"""
    profile_file = PROJECT_ROOT / "data" / "profiles" / f"{profile_id}.json"

    if not profile_file.exists():
        raise HTTPException(status_code=404, detail="Profile not found")

    profile_file.unlink()
    return {"status": "deleted", "id": profile_id}


@app.post("/api/profiles/verify")
async def verify_speaker(audio: UploadFile = File(...)):
    """Verify speaker (placeholder, no-op)"""
    # This is a placeholder - actual implementation would use voice recognition
    return {
        "status": "not_implemented",
        "message": "Voice verification requires additional setup"
    }


# ========== PROCESSING ==========

@app.post("/api/extract")
async def extract_insights(file: UploadFile = File(...)):
    """Extract insights from a transcript file"""
    try:
        content = await file.read()
        text = content.decode("utf-8")

        # Use classifier for extraction
        classifier = get_classifier()
        insights = []

        # Split into chunks and analyze
        lines = text.split("\n")
        for line in lines:
            if line.strip():
                result = classifier.classify(line, sender="Unknown")
                if result.confidence > 0.5:
                    insights.append(result.to_dict())

        return {
            "status": "completed",
            "insights_count": len(insights),
            "insights": insights[:50]  # Return top 50
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/process")
async def process_pending():
    """Process pending transcriptions"""
    try:
        pka_script = PROJECT_ROOT / "pka"
        result = subprocess.run(
            [sys.executable, str(pka_script), "process"],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=300
        )
        return {
            "status": "completed",
            "output": result.stdout
        }
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=504, detail="Processing timeout")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/process/status")
async def get_process_status():
    """Get processing status"""
    pending_dir = PROJECT_ROOT / "data" / "pending"
    pending_count = 0

    if pending_dir.exists():
        pending_count = len(list(pending_dir.glob("*.txt")))

    return {
        "pending_files": pending_count,
        "status": "idle" if pending_count == 0 else "has_pending"
    }


# ========== TASK MANAGEMENT ==========

@app.get("/api/tasks")
async def get_tasks(status: str = None, limit: int = 100):
    """Get tasks"""
    try:
        tasks_db = get_tasks_db()
        tasks = tasks_db.get_all_tasks(status=status, limit=limit)
        return {"tasks": tasks}
    except Exception as e:
        # Fallback to file-based tasks
        tasks_file = PROJECT_ROOT / "data" / "tasks.json"
        if tasks_file.exists():
            tasks = json.loads(tasks_file.read_text())
            if status:
                tasks = [t for t in tasks if t.get("status") == status]
            return {"tasks": tasks[:limit]}
        return {"tasks": []}


@app.post("/api/tasks")
async def create_task(request: TaskRequest):
    """Create a new task"""
    try:
        tasks_db = get_tasks_db()
        task_id = tasks_db.add_task(
            content=request.content,
            assignee=request.assignee,
            due_date=request.due_date,
            priority=request.priority,
            source=request.source
        )
        return {"status": "created", "id": task_id}
    except Exception as e:
        # Fallback to file-based tasks
        tasks_file = PROJECT_ROOT / "data" / "tasks.json"
        tasks = []
        if tasks_file.exists():
            tasks = json.loads(tasks_file.read_text())

        task = {
            "id": len(tasks) + 1,
            "content": request.content,
            "assignee": request.assignee,
            "due_date": request.due_date,
            "priority": request.priority,
            "status": "pending",
            "source": request.source,
            "created": datetime.now().isoformat()
        }
        tasks.append(task)

        tasks_file.parent.mkdir(parents=True, exist_ok=True)
        tasks_file.write_text(json.dumps(tasks, indent=2))
        return {"status": "created", "id": task["id"]}


@app.put("/api/tasks/{task_id}")
async def update_task(task_id: int, request: TaskUpdateRequest):
    """Update a task"""
    try:
        tasks_db = get_tasks_db()
        updates = {k: v for k, v in request.dict().items() if v is not None}
        tasks_db.update_task(task_id, **updates)
        return {"status": "updated", "id": task_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.put("/api/tasks/{task_id}/complete")
async def complete_task(task_id: int):
    """Mark a task as complete"""
    try:
        tasks_db = get_tasks_db()
        tasks_db.complete_task(task_id)
        return {"status": "completed", "id": task_id}
    except Exception as e:
        # Fallback to file-based
        tasks_file = PROJECT_ROOT / "data" / "tasks.json"
        if tasks_file.exists():
            tasks = json.loads(tasks_file.read_text())
            for task in tasks:
                if task.get("id") == task_id:
                    task["status"] = "completed"
                    task["completed_at"] = datetime.now().isoformat()
                    break
            tasks_file.write_text(json.dumps(tasks, indent=2))
        return {"status": "completed", "id": task_id}


@app.delete("/api/tasks/{task_id}")
async def delete_task(task_id: int):
    """Delete a task"""
    try:
        tasks_db = get_tasks_db()
        tasks_db.delete_task(task_id)
        return {"status": "deleted", "id": task_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ========== BRIEFING ==========

@app.get("/api/briefing")
async def get_briefing():
    """Get today's executive briefing"""
    try:
        generator = get_briefing_generator()
        briefing = generator.generate_daily_briefing(use_ai_summary=True)
        return briefing.to_dict()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/briefing/person/{name}")
async def get_person_briefing(name: str):
    """Get briefing for a specific person"""
    try:
        generator = get_briefing_generator()
        return generator.generate_person_briefing(name)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ========== SENTIMENT ==========

@app.get("/api/sentiment")
async def get_sentiment_overview(days: int = 7):
    """Get sentiment overview for the last N days"""
    try:
        db = get_db()
        return db.get_sentiment_summary(days=days)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/sentiment/person/{name}")
async def get_person_sentiment(name: str):
    """Get sentiment data for a specific person"""
    try:
        db = get_db()
        insights = db.get_insights_by_person(name, limit=50)
        concerns = db.get_concerns_by_person(name, limit=20)

        # Group by category
        by_category = {}
        for insight in insights:
            cat = insight['category']
            by_category[cat] = by_category.get(cat, 0) + 1

        return {
            "person": name,
            "total_insights": len(insights),
            "open_concerns": len(concerns),
            "by_category": by_category,
            "recent_concerns": concerns[:5]
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/classify")
async def classify_message(request: ClassifyRequest):
    """Classify a message's sentiment"""
    try:
        classifier = get_classifier()
        result = classifier.classify(request.text, request.sender)
        return result.to_dict()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/analyze")
async def analyze_messages(request: AnalyzeRequest):
    """Analyze multiple messages for sentiment"""
    try:
        classifier = get_classifier()
        results = []
        for msg in request.messages:
            result = classifier.classify(
                msg.get("text", ""),
                msg.get("sender", "Unknown")
            )
            results.append(result.to_dict())
        return {"results": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ========== ALERTS ==========

@app.get("/api/alerts")
async def get_alerts():
    """Get active alerts"""
    try:
        db = get_db()
        return db.get_active_alerts()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/alerts/{alert_id}/ack")
async def acknowledge_alert(alert_id: int):
    """Acknowledge an alert"""
    try:
        db = get_db()
        db.acknowledge_alert(alert_id)
        return {"status": "acknowledged", "alert_id": alert_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/alerts/{alert_id}/resolve")
async def resolve_alert(alert_id: int):
    """Resolve an alert"""
    try:
        db = get_db()
        db.resolve_alert(alert_id)
        return {"status": "resolved", "alert_id": alert_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/alerts/check")
async def check_alerts():
    """Check for new alerts"""
    try:
        engine = get_alert_engine()
        new_alerts = engine.check_all()
        return {
            "new_alerts": len(new_alerts),
            "alerts": [a.to_dict() for a in new_alerts]
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ========== PEOPLE ==========

@app.get("/api/people")
async def get_people():
    """Get all people profiles"""
    try:
        db = get_db()
        return db.get_all_people()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/people/{name}")
async def get_person(name: str):
    """Get a person's profile and insights"""
    try:
        db = get_db()
        person = db.get_person(name)
        if not person:
            raise HTTPException(status_code=404, detail=f"Person '{name}' not found")

        insights = db.get_insights_by_person(name, limit=30)
        concerns = db.get_concerns_by_person(name, limit=10)

        return {
            "info": person,
            "insights": insights,
            "concerns": concerns
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ========== FOLLOWUPS ==========

@app.get("/api/followups")
async def get_followups():
    """Get pending follow-ups"""
    try:
        db = get_db()
        return db.get_pending_followups()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/followups/{followup_id}/complete")
async def complete_followup(followup_id: int):
    """Mark a follow-up as complete"""
    try:
        db = get_db()
        db.complete_followup(followup_id)
        return {"status": "completed", "followup_id": followup_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ========== SEARCH ==========

@app.get("/api/search")
async def search(q: str = Query(..., min_length=2)):
    """Search the knowledge base"""
    try:
        chat_instance = get_chat()
        results = chat_instance.search_knowledge(q, n_results=10)
        return {"query": q, "results": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ========== CHAT ==========

@app.post("/api/chat")
async def chat_endpoint(request: ChatRequest):
    """Chat with local AI"""
    try:
        chat_instance = get_chat()
        response = chat_instance.ask(request.question)
        return {
            "question": request.question,
            "response": response,
            "timestamp": datetime.now().isoformat()
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/ask")
async def ask_question(request: ChatRequest):
    """Ask a single question (alias for chat)"""
    return await chat_endpoint(request)


# ========== ACTIONS ==========

@app.get("/api/actions")
async def get_priority_actions(limit: int = 10):
    """Get prioritized list of actions"""
    try:
        engine = get_alert_engine()
        return engine.get_priority_actions(limit=limit)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ========== INSIGHTS ==========

@app.get("/api/insights/concerns")
async def get_concerns(limit: int = 50):
    """Get open concerns"""
    try:
        db = get_db()
        return db.get_open_concerns(limit=limit)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/insights/questions")
async def get_unanswered_questions(hours: int = 24):
    """Get unanswered questions"""
    try:
        db = get_db()
        return db.get_unanswered_questions(hours_threshold=hours)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/insights/{insight_id}/resolve")
async def resolve_insight(insight_id: int):
    """Mark an insight as resolved"""
    try:
        db = get_db()
        db.resolve_insight(insight_id)
        return {"status": "resolved", "insight_id": insight_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ========== JIRA INTEGRATION (READ-ONLY) ==========

@app.get("/api/jira/sprint")
async def get_sprint_metrics():
    """Get current sprint metrics from Jira (READ-ONLY)"""
    try:
        from integrations.jira_client import JiraClient
        client = JiraClient()
        metrics = client.get_sprint_metrics()
        if metrics:
            return metrics.to_dict()
        return {"error": "No active sprint found"}
    except ImportError:
        return {"error": "Jira client not available"}
    except Exception as e:
        return {"error": str(e)}


@app.get("/api/jira/blocked")
async def get_blocked_tickets():
    """Get blocked tickets from Jira (READ-ONLY)"""
    try:
        from integrations.jira_client import JiraClient
        client = JiraClient()
        tickets = client.get_blocked_tickets()
        return {"tickets": [t.to_dict() for t in tickets]}
    except ImportError:
        return {"tickets": [], "error": "Jira client not available"}
    except Exception as e:
        return {"tickets": [], "error": str(e)}


@app.get("/api/jira/my-tickets")
async def get_my_tickets():
    """Get tickets assigned to current user (READ-ONLY)"""
    try:
        from integrations.jira_client import JiraClient
        client = JiraClient()
        tickets = client.get_my_tickets()
        return {"tickets": [t.to_dict() for t in tickets]}
    except ImportError:
        return {"tickets": [], "error": "Jira client not available"}
    except Exception as e:
        return {"tickets": [], "error": str(e)}


# ========== CALENDAR (READ-ONLY via CDP) ==========

@app.get("/api/calendar/today")
async def get_today_meetings():
    """Get today's meetings from Teams calendar (READ-ONLY)"""
    try:
        from browser.teams_calendar_scraper import get_today_calendar
        meetings = await get_today_calendar()
        return {"meetings": [m.to_dict() for m in meetings]}
    except ImportError:
        return {"meetings": [], "error": "Calendar scraper not available"}
    except Exception as e:
        return {"meetings": [], "error": str(e)}


# ========== WEBSOCKET ==========

# Connected WebSocket clients
connected_clients: List[WebSocket] = []


@app.websocket("/ws/alerts")
async def websocket_alerts(websocket: WebSocket):
    """WebSocket for real-time alerts"""
    await websocket.accept()
    connected_clients.append(websocket)

    try:
        while True:
            # Check for new alerts periodically
            await asyncio.sleep(30)

            try:
                engine = get_alert_engine()
                new_alerts = engine.check_all()

                if new_alerts:
                    await websocket.send_json({
                        "type": "alerts",
                        "count": len(new_alerts),
                        "alerts": [a.to_dict() for a in new_alerts]
                    })
            except Exception as e:
                print(f"[WebSocket] Alert check failed: {e}")

    except WebSocketDisconnect:
        connected_clients.remove(websocket)
    except Exception as e:
        print(f"[WebSocket] Error: {e}")
        if websocket in connected_clients:
            connected_clients.remove(websocket)


@app.websocket("/ws/live")
async def websocket_live_transcript(websocket: WebSocket):
    """WebSocket for live transcription updates"""
    await websocket.accept()

    transcript_file = PROJECT_ROOT / "logs" / "live_transcript.txt"
    last_pos = 0

    try:
        while True:
            await asyncio.sleep(1)

            if transcript_file.exists():
                with open(transcript_file, "r") as f:
                    f.seek(last_pos)
                    new_content = f.read()
                    if new_content:
                        await websocket.send_json({
                            "type": "transcript",
                            "text": new_content
                        })
                        last_pos = f.tell()
    except WebSocketDisconnect:
        pass
    except Exception as e:
        print(f"[WebSocket Live] Error: {e}")


async def broadcast_alert(alert: dict):
    """Broadcast an alert to all connected clients"""
    for client in connected_clients:
        try:
            await client.send_json({
                "type": "alert",
                "alert": alert
            })
        except Exception:
            pass


# Meeting WebSocket clients
meeting_clients: List[WebSocket] = []


@app.websocket("/ws/meetings")
async def websocket_meetings(websocket: WebSocket):
    """
    WebSocket for real-time meeting events.
    Polls shared file for events from caption monitor process.

    Events:
    - meeting_started: When a Teams call begins (includes title, attendees)
    - caption: Live captions with speaker attribution
    - meeting_ended: When call ends (includes stats)
    - summary_ready: AI-generated meeting summary
    - status_update: System status updates
    """
    await websocket.accept()
    meeting_clients.append(websocket)

    try:
        from events.meeting_events import get_event_bus
        event_bus = get_event_bus()

        # Track position in event file
        event_index = 0

        # Send current meeting state
        state = event_bus.get_meeting_state()
        if state.get('in_meeting'):
            await websocket.send_json({
                "event_type": "meeting_started",
                "timestamp": state.get('start_time', datetime.now().isoformat()),
                "session_id": state.get('session_id', ''),
                "data": {
                    "title": state.get('title', 'Meeting'),
                    "attendees": state.get('attendees', [])
                }
            })

        # Send recent events to catch up
        recent = event_bus.get_recent_events(50)
        for event in recent:
            await websocket.send_json(event.to_dict())
        event_index = len(recent)

        # Poll for new events from shared file
        while True:
            await asyncio.sleep(0.5)  # Poll every 500ms

            # Get new events since last check
            new_events, new_index = event_bus.get_new_events(event_index)

            for event in new_events:
                await websocket.send_json(event)

            event_index = new_index

            # Send heartbeat every 30 seconds worth of polls
            # (This happens automatically via the event stream)

    except WebSocketDisconnect:
        if websocket in meeting_clients:
            meeting_clients.remove(websocket)
    except Exception as e:
        print(f"[WebSocket Meetings] Error: {e}")
        if websocket in meeting_clients:
            meeting_clients.remove(websocket)


@app.get("/api/meetings/status")
async def get_meeting_status():
    """Get current meeting status"""
    try:
        from events.meeting_events import get_event_bus
        event_bus = get_event_bus()

        return {
            "in_meeting": event_bus.is_in_meeting(),
            "session_id": event_bus.get_current_session(),
            "connected_clients": len(meeting_clients)
        }
    except Exception as e:
        return {"in_meeting": False, "error": str(e)}


@app.get("/api/meetings/recent-events")
async def get_recent_meeting_events(count: int = 50):
    """Get recent meeting events"""
    try:
        from events.meeting_events import get_event_bus
        event_bus = get_event_bus()

        events = event_bus.get_recent_events(count)
        return {"events": [e.to_dict() for e in events]}
    except Exception as e:
        return {"events": [], "error": str(e)}


# ========== STARTUP ==========

@app.on_event("startup")
async def startup():
    """Initialize on startup"""
    print("=" * 60)
    print("PKA Chief of Staff - Starting")
    print("=" * 60)
    print("All data processing is local - no cloud dependencies")
    print("Access at: http://localhost:8080")
    print("API docs: http://localhost:8080/docs")
    print("=" * 60)


# ========== MAIN ==========

def run_server(host: str = "127.0.0.1", port: int = 8080):
    """Run the FastAPI server"""
    import uvicorn
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    run_server()
