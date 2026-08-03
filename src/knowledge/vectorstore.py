#!/usr/bin/env /usr/bin/python3
"""
Vector Store for Personal Knowledge Assistant
ChromaDB-based semantic search over meeting transcripts
"""

import os
import sys
import json
import argparse
import chromadb
from chromadb.config import Settings

# Configuration — resolve BASE_DIR from this file's location so data stays with
# the runtime (local, e.g. ~/pka). NEVER hardcode ~/Documents (OneDrive-synced).
BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CHROMA_DIR = os.path.join(BASE_DIR, "data/chromadb")
TRANSCRIPTS_DIR = os.path.join(BASE_DIR, "data/transcripts")
EXTRACTIONS_DIR = os.path.join(BASE_DIR, "data/extractions")
LIVE_TRANSCRIPTS_DIR = os.path.join(BASE_DIR, "data/live_transcripts")

COLLECTION_NAME = "meetings"

# Live session settings
LIVE_CHUNK_WORDS = 200  # Index every N words
LIVE_CHUNK_SECONDS = 30  # Or every N seconds


class OllamaEmbeddings:
    """Generate embeddings using Ollama"""

    def __init__(self, model="nomic-embed-text"):
        self.model = model
        self.base_url = "http://localhost:11434"

    def embed(self, texts):
        """Generate embeddings for a list of texts"""
        import requests

        embeddings = []
        for text in texts:
            response = requests.post(
                f"{self.base_url}/api/embeddings",
                json={"model": self.model, "prompt": text},
                timeout=30
            )
            response.raise_for_status()
            embedding = response.json().get("embedding", [])
            embeddings.append(embedding)
        return embeddings


class KnowledgeBase:
    """Manages meeting knowledge in ChromaDB"""

    def __init__(self):
        os.makedirs(CHROMA_DIR, exist_ok=True)

        # Initialize ChromaDB
        self.client = chromadb.PersistentClient(path=CHROMA_DIR)
        self.embedder = OllamaEmbeddings()

        # Get or create collection
        self.collection = self.client.get_or_create_collection(
            name=COLLECTION_NAME,
            metadata={"description": "Meeting transcripts and extractions"}
        )

    def add_transcript(self, session_name):
        """Add a transcript to the knowledge base"""
        transcript_file = os.path.join(TRANSCRIPTS_DIR, f"{session_name}.json")

        if not os.path.exists(transcript_file):
            raise FileNotFoundError(f"Transcript not found: {transcript_file}")

        with open(transcript_file, "r") as f:
            transcript = json.load(f)

        full_text = transcript.get("full_text", "")
        if not full_text.strip():
            print(f"Skipping empty transcript: {session_name}")
            return

        # Check if already indexed
        existing = self.collection.get(ids=[f"transcript_{session_name}"])
        if existing["ids"]:
            print(f"Transcript already indexed: {session_name}")
            return

        # Split into chunks for better retrieval
        chunks = self._split_text(full_text, chunk_size=500, overlap=50)

        # Generate embeddings
        print(f"Generating embeddings for {len(chunks)} chunks...")
        embeddings = self.embedder.embed(chunks)

        # Add to collection
        ids = [f"{session_name}_chunk_{i}" for i in range(len(chunks))]
        metadatas = [{
            "session_id": session_name,
            "date": transcript.get("date", ""),
            "chunk_index": i,
            "type": "transcript"
        } for i in range(len(chunks))]

        self.collection.add(
            ids=ids,
            embeddings=embeddings,
            documents=chunks,
            metadatas=metadatas
        )

        # Also add full transcript as single document
        full_embedding = self.embedder.embed([full_text[:8000]])[0]  # Limit size
        self.collection.add(
            ids=[f"transcript_{session_name}"],
            embeddings=[full_embedding],
            documents=[full_text[:8000]],
            metadatas=[{
                "session_id": session_name,
                "date": transcript.get("date", ""),
                "type": "full_transcript"
            }]
        )

        print(f"Added transcript: {session_name} ({len(chunks)} chunks)")

    def add_extraction(self, session_name):
        """Add extraction data to knowledge base"""
        extraction_file = os.path.join(EXTRACTIONS_DIR, f"{session_name}.json")

        if not os.path.exists(extraction_file):
            return

        with open(extraction_file, "r") as f:
            extraction = json.load(f)

        # Add tasks
        for i, task in enumerate(extraction.get("tasks", [])):
            task_text = f"Task for {task.get('who', 'unknown')}: {task.get('task', '')}. Due: {task.get('due', 'no deadline')}. Context: {task.get('context', '')}"

            task_id = f"{session_name}_task_{i}"
            existing = self.collection.get(ids=[task_id])
            if existing["ids"]:
                continue

            embedding = self.embedder.embed([task_text])[0]
            self.collection.add(
                ids=[task_id],
                embeddings=[embedding],
                documents=[task_text],
                metadatas=[{
                    "session_id": session_name,
                    "date": extraction.get("date", ""),
                    "type": "task",
                    "who": task.get("who", ""),
                    "due": task.get("due", "")
                }]
            )

        # Add summary
        summary = extraction.get("summary", {})
        if summary:
            summary_text = f"Meeting summary: {summary.get('overview', '')}. Key points: {', '.join(summary.get('key_points', []))}."

            summary_id = f"{session_name}_summary"
            existing = self.collection.get(ids=[summary_id])
            if not existing["ids"]:
                embedding = self.embedder.embed([summary_text])[0]
                self.collection.add(
                    ids=[summary_id],
                    embeddings=[embedding],
                    documents=[summary_text],
                    metadatas=[{
                        "session_id": session_name,
                        "date": extraction.get("date", ""),
                        "type": "summary"
                    }]
                )

        print(f"Added extraction: {session_name}")

    def _split_text(self, text, chunk_size=500, overlap=50):
        """Split text into overlapping chunks"""
        words = text.split()
        chunks = []
        start = 0

        while start < len(words):
            end = min(start + chunk_size, len(words))
            chunk = " ".join(words[start:end])
            chunks.append(chunk)
            start += chunk_size - overlap

        return chunks if chunks else [text]

    def search(self, query, n_results=5, filter_type=None):
        """Search the knowledge base"""
        # Generate query embedding
        query_embedding = self.embedder.embed([query])[0]

        # Build filter
        where = None
        if filter_type:
            where = {"type": filter_type}

        # Search
        results = self.collection.query(
            query_embeddings=[query_embedding],
            n_results=n_results,
            where=where,
            include=["documents", "metadatas", "distances"]
        )

        return results

    def ask(self, question):
        """Answer a question using RAG"""
        # Add parent to path for imports
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        from llm.ollama_client import OllamaClient

        # Search for relevant context
        results = self.search(question, n_results=3)

        if not results["documents"][0]:
            return "No relevant information found in the knowledge base."

        # Build context from results
        context = "\n\n".join(results["documents"][0])

        # Generate answer
        prompt = f"""Based on the following meeting context, answer the question.

CONTEXT:
{context}

QUESTION: {question}

ANSWER (be concise and specific, cite the meeting if relevant):"""

        client = OllamaClient()
        answer = client.generate(prompt, temperature=0.3)

        return answer

    def add_chat_messages(self, messages: list, chat_name: str = "Teams Chat"):
        """
        Add Teams chat messages to the knowledge base.

        Args:
            messages: List of dicts with 'sender', 'text', 'timestamp' keys
            chat_name: Name of the chat/channel

        Returns:
            Number of messages indexed
        """
        if not messages:
            return 0

        print(f"[KnowledgeBase] Indexing {len(messages)} chat messages from {chat_name}...")

        # Prepare documents in batches
        batch_size = 50
        indexed_count = 0

        for i in range(0, len(messages), batch_size):
            batch = messages[i:i + batch_size]

            ids = []
            documents = []
            metadatas = []

            for idx, msg in enumerate(batch):
                sender = msg.get('sender', 'Unknown')
                text = msg.get('text', '')
                timestamp = msg.get('timestamp', '')

                if not text.strip():
                    continue

                # Create unique document ID using hash of content
                import hashlib
                content_hash = hashlib.md5(f"{text[:50]}{idx}".encode()).hexdigest()[:8]
                doc_id = f"chat_{timestamp}_{sender}_{content_hash}".replace(" ", "_")[:100]

                # Format document text
                doc_text = f"[{sender}] ({timestamp}): {text}"

                # Metadata
                meta = {
                    "type": "chat_message",
                    "source": "teams_chat",
                    "chat_name": chat_name,
                    "sender": sender,
                    "timestamp": str(timestamp),
                    "date": str(timestamp)[:10] if timestamp else ""
                }

                ids.append(doc_id)
                documents.append(doc_text)
                metadatas.append(meta)

            if not documents:
                continue

            try:
                # Generate embeddings
                embeddings = self.embedder.embed(documents)

                # Add to collection
                self.collection.add(
                    ids=ids,
                    documents=documents,
                    embeddings=embeddings,
                    metadatas=metadatas
                )

                indexed_count += len(documents)
                print(f"[KnowledgeBase] Indexed batch {i//batch_size + 1}: {len(documents)} messages")

            except Exception as e:
                print(f"[KnowledgeBase] Error indexing batch: {e}")

        print(f"[KnowledgeBase] Total indexed: {indexed_count} messages")
        return indexed_count

    def get_stats(self):
        """Get knowledge base statistics"""
        count = self.collection.count()
        return {
            "total_documents": count,
            "collection_name": COLLECTION_NAME
        }

    # ==================== LIVE SESSION METHODS ====================

    def start_live_session(self, session_id: str, metadata: dict = None):
        """
        Initialize a live transcription session for real-time indexing.

        Args:
            session_id: Unique session identifier
            metadata: Optional session metadata (date, participants, etc.)
        """
        from datetime import datetime

        self._live_session = {
            "session_id": session_id,
            "start_time": datetime.now().isoformat(),
            "metadata": metadata or {},
            "segments": [],
            "text_buffer": [],
            "word_count": 0,
            "chunk_count": 0,
            "last_index_time": datetime.now()
        }

        print(f"[KnowledgeBase] Started live session: {session_id}")

    def add_live_segment(self, segment: dict):
        """
        Add a transcription segment in real-time.

        Buffers segments and indexes when buffer reaches threshold.

        Args:
            segment: Dict with 'text', 'speaker', 'time' keys
        """
        from datetime import datetime

        if not hasattr(self, '_live_session') or self._live_session is None:
            print("[KnowledgeBase] No active live session")
            return

        text = segment.get("text", "").strip()
        if not text:
            return

        # Add to buffer
        speaker = segment.get("speaker", "Unknown")
        self._live_session["segments"].append(segment)
        self._live_session["text_buffer"].append(f"{speaker}: {text}")
        self._live_session["word_count"] += len(text.split())

        # Check if we should index
        should_index = False
        now = datetime.now()

        # Index every N words
        buffer_words = sum(len(t.split()) for t in self._live_session["text_buffer"])
        if buffer_words >= LIVE_CHUNK_WORDS:
            should_index = True

        # Or every N seconds
        elapsed = (now - self._live_session["last_index_time"]).total_seconds()
        if elapsed >= LIVE_CHUNK_SECONDS and self._live_session["text_buffer"]:
            should_index = True

        if should_index:
            self._index_live_buffer()

    def _index_live_buffer(self):
        """Index the current text buffer"""
        from datetime import datetime

        if not self._live_session["text_buffer"]:
            return

        session_id = self._live_session["session_id"]
        chunk_num = self._live_session["chunk_count"]
        chunk_text = "\n".join(self._live_session["text_buffer"])

        try:
            # Generate embedding
            embedding = self.embedder.embed([chunk_text])[0]

            # Add to collection
            chunk_id = f"{session_id}_live_chunk_{chunk_num}"
            self.collection.add(
                ids=[chunk_id],
                embeddings=[embedding],
                documents=[chunk_text],
                metadatas=[{
                    "session_id": session_id,
                    "date": self._live_session["metadata"].get("date", ""),
                    "type": "live_transcript",
                    "chunk_index": chunk_num
                }]
            )

            # Update state
            self._live_session["chunk_count"] += 1
            self._live_session["text_buffer"] = []
            self._live_session["last_index_time"] = datetime.now()

            print(f"[KnowledgeBase] Indexed live chunk {chunk_num} ({len(chunk_text)} chars)")

        except Exception as e:
            print(f"[KnowledgeBase] Error indexing live buffer: {e}")

    def end_live_session(self) -> dict:
        """
        End the live session and index remaining buffer.

        Returns:
            Session statistics
        """
        from datetime import datetime

        if not hasattr(self, '_live_session') or self._live_session is None:
            return {}

        # Index remaining buffer
        if self._live_session["text_buffer"]:
            self._index_live_buffer()

        session_id = self._live_session["session_id"]
        stats = {
            "session_id": session_id,
            "segment_count": len(self._live_session["segments"]),
            "word_count": self._live_session["word_count"],
            "chunk_count": self._live_session["chunk_count"]
        }

        print(f"[KnowledgeBase] Ended live session: {session_id}")
        print(f"  Segments: {stats['segment_count']}, Words: {stats['word_count']}, Chunks indexed: {stats['chunk_count']}")

        self._live_session = None
        return stats

    def add_live_transcript(self, session_id: str):
        """Add a completed live transcript to the knowledge base"""
        transcript_file = os.path.join(LIVE_TRANSCRIPTS_DIR, f"{session_id}.json")

        if not os.path.exists(transcript_file):
            print(f"[KnowledgeBase] Live transcript not found: {session_id}")
            return

        with open(transcript_file, "r") as f:
            transcript = json.load(f)

        full_text = transcript.get("full_text", "")
        if not full_text.strip():
            print(f"[KnowledgeBase] Skipping empty live transcript: {session_id}")
            return

        # Check if already indexed
        existing = self.collection.get(ids=[f"live_transcript_{session_id}"])
        if existing["ids"]:
            print(f"[KnowledgeBase] Live transcript already indexed: {session_id}")
            return

        # Split and index
        chunks = self._split_text(full_text, chunk_size=500, overlap=50)

        print(f"[KnowledgeBase] Indexing live transcript: {session_id} ({len(chunks)} chunks)")
        embeddings = self.embedder.embed(chunks)

        ids = [f"{session_id}_chunk_{i}" for i in range(len(chunks))]
        metadatas = [{
            "session_id": session_id,
            "date": transcript.get("date", ""),
            "chunk_index": i,
            "type": "live_transcript"
        } for i in range(len(chunks))]

        self.collection.add(
            ids=ids,
            embeddings=embeddings,
            documents=chunks,
            metadatas=metadatas
        )

        # Add full transcript reference
        full_embedding = self.embedder.embed([full_text[:8000]])[0]
        self.collection.add(
            ids=[f"live_transcript_{session_id}"],
            embeddings=[full_embedding],
            documents=[full_text[:8000]],
            metadatas=[{
                "session_id": session_id,
                "date": transcript.get("date", ""),
                "type": "full_live_transcript",
                "speaker_count": transcript.get("speaker_count", 0),
                "duration": transcript.get("duration_seconds", 0)
            }]
        )

        print(f"[KnowledgeBase] Added live transcript: {session_id}")

    def index_all(self):
        """Index all available transcripts and extractions"""
        # Index transcripts
        if os.path.isdir(TRANSCRIPTS_DIR):
            for filename in sorted(os.listdir(TRANSCRIPTS_DIR)):
                if filename.endswith(".json"):
                    session_name = filename[:-5]
                    try:
                        self.add_transcript(session_name)
                    except Exception as e:
                        print(f"Error indexing transcript {session_name}: {e}")

        # Index extractions
        if os.path.isdir(EXTRACTIONS_DIR):
            for filename in sorted(os.listdir(EXTRACTIONS_DIR)):
                if filename.endswith(".json"):
                    session_name = filename[:-5]
                    try:
                        self.add_extraction(session_name)
                    except Exception as e:
                        print(f"Error indexing extraction {session_name}: {e}")


def main():
    """CLI interface"""
    parser = argparse.ArgumentParser(description="Knowledge Base Management")
    parser.add_argument("--index", action="store_true", help="Index all transcripts")
    parser.add_argument("--add", help="Add specific session to index")
    parser.add_argument("--search", help="Search the knowledge base")
    parser.add_argument("--ask", help="Ask a question (RAG)")
    parser.add_argument("--stats", action="store_true", help="Show statistics")

    args = parser.parse_args()

    kb = KnowledgeBase()

    if args.stats:
        stats = kb.get_stats()
        print(f"\nKnowledge Base Statistics:")
        print(f"  Total documents: {stats['total_documents']}")
        print(f"  Collection: {stats['collection_name']}")
        return

    if args.index:
        print("Indexing all transcripts and extractions...")
        kb.index_all()
        stats = kb.get_stats()
        print(f"\nDone. Total documents: {stats['total_documents']}")
        return

    if args.add:
        kb.add_transcript(args.add)
        kb.add_extraction(args.add)
        return

    if args.search:
        results = kb.search(args.search)
        print(f"\nSearch results for: '{args.search}'")
        print("-" * 60)
        for i, (doc, meta) in enumerate(zip(results["documents"][0], results["metadatas"][0])):
            print(f"\n{i+1}. [{meta.get('type', 'unknown')}] {meta.get('session_id', 'N/A')}")
            print(f"   {doc[:200]}...")
        return

    if args.ask:
        print(f"\nQuestion: {args.ask}")
        print("-" * 60)
        answer = kb.ask(args.ask)
        print(f"\nAnswer:\n{answer}")
        return

    parser.print_help()


if __name__ == "__main__":
    main()
