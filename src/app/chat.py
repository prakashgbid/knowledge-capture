#!/usr/bin/env python3
"""
Local AI Chat for PKA Chief of Staff

Interactive chat using 100% local AI (Ollama + ChromaDB).
No data is sent to any cloud service.

Features:
- RAG (Retrieval Augmented Generation) with knowledge base
- Context-aware responses
- Team and project knowledge
"""

import sys
import os
import requests
from typing import List, Dict, Optional
from datetime import datetime

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


class LocalAIChat:
    """
    Interactive chat using 100% local AI.

    Uses Ollama for inference and ChromaDB for knowledge retrieval.
    All processing happens on this machine - no cloud dependencies.
    """

    SYSTEM_PROMPT = """You are PKA (Personal Knowledge Assistant), an AI assistant helping a Technology Director manage their team at an enterprise software company.

You have access to:
- Team chat messages from Microsoft Teams
- Meeting transcripts and call recordings
- Project information and context

Your role is to:
- Answer questions about team members, projects, and communications
- Identify concerns, frustrations, and questions from the team
- Help prioritize and track follow-ups
- Provide insights about team sentiment and dynamics

Be concise and actionable in your responses. Focus on facts from the knowledge base.
If you don't have enough information to answer, say so clearly.
Never make up information about team members or project details."""

    def __init__(self, model: str = "llama3:8b",
                 ollama_url: str = "http://localhost:11434"):
        """
        Initialize local AI chat.

        Args:
            model: Ollama model to use for generation
            ollama_url: Ollama server URL
        """
        self.model = model
        self.ollama_url = ollama_url
        self.kb = None
        self.db = None
        self._init_knowledge_sources()

    def _init_knowledge_sources(self):
        """Initialize knowledge base and insights database"""
        try:
            from knowledge.vectorstore import KnowledgeBase
            self.kb = KnowledgeBase()
        except Exception as e:
            print(f"[LocalAIChat] Knowledge base not available: {e}")

        try:
            from storage.insights_db import get_db
            self.db = get_db()
        except Exception as e:
            print(f"[LocalAIChat] Insights database not available: {e}")

    def ask(self, question: str, include_context: bool = True) -> str:
        """
        Ask a question and get an AI response.

        Args:
            question: The question to ask
            include_context: Whether to search knowledge base for context

        Returns:
            AI response string
        """
        # Build context from knowledge sources
        context_parts = []

        if include_context:
            # Search knowledge base (vector search)
            if self.kb:
                try:
                    kb_results = self.kb.search(question, n_results=5)
                    if kb_results:
                        context_parts.append("=== Relevant Communications ===")
                        for doc in kb_results:
                            source = doc.get('metadata', {}).get('source', 'unknown')
                            text = doc.get('text', doc.get('content', ''))[:400]
                            context_parts.append(f"[{source}]\n{text}\n")
                except Exception as e:
                    print(f"[LocalAIChat] KB search failed: {e}")

            # Get insights from database
            if self.db:
                try:
                    # Check if question is about a specific person
                    people = self.db.get_all_people()
                    mentioned_person = None
                    for person in people:
                        if person['name'].lower() in question.lower():
                            mentioned_person = person['name']
                            break

                    if mentioned_person:
                        context_parts.append(f"\n=== Information about {mentioned_person} ===")
                        insights = self.db.get_insights_by_person(mentioned_person, limit=10)
                        for insight in insights[:5]:
                            context_parts.append(
                                f"- [{insight['category']}] {insight['content'][:150]}"
                            )
                        concerns = self.db.get_concerns_by_person(mentioned_person, limit=5)
                        if concerns:
                            context_parts.append(f"\nOpen concerns: {len(concerns)}")
                            for c in concerns[:3]:
                                context_parts.append(f"  - {c['content'][:100]}")
                except Exception as e:
                    print(f"[LocalAIChat] DB query failed: {e}")

        context_text = "\n".join(context_parts) if context_parts else "No specific context available."

        # Build prompt
        prompt = f"""{self.SYSTEM_PROMPT}

Context from knowledge base:
{context_text}

User question: {question}

Provide a helpful, concise response based on the available context:"""

        # Query Ollama
        try:
            response = self._query_ollama(prompt)
            return response.strip()
        except Exception as e:
            return f"Error generating response: {e}"

    def search_knowledge(self, query: str, n_results: int = 10) -> List[Dict]:
        """
        Search the knowledge base without generating a response.

        Args:
            query: Search query
            n_results: Maximum results to return

        Returns:
            List of matching documents
        """
        if not self.kb:
            return []

        try:
            results = self.kb.search(query, n_results=n_results)
            return results
        except Exception as e:
            print(f"[LocalAIChat] Search failed: {e}")
            return []

    def get_person_summary(self, name: str) -> str:
        """
        Get a summary about a specific person.

        Args:
            name: Person's name

        Returns:
            Summary string
        """
        if not self.db:
            return "Insights database not available."

        try:
            person = self.db.get_person(name)
            if not person:
                return f"No information found for '{name}'"

            insights = self.db.get_insights_by_person(name, limit=20)
            concerns = self.db.get_concerns_by_person(name, limit=10)

            # Build summary
            summary_parts = [
                f"=== {name} ===",
                f"Role: {person.get('role', 'Unknown')}",
                f"Team: {person.get('team', 'Unknown')}",
                f"Sentiment trend: {person.get('sentiment_trend', 'stable')}",
                f"Last interaction: {person.get('last_interaction', 'Unknown')}",
                f"",
                f"Open concerns: {len(concerns)}",
                f"Total insights: {len(insights)}",
            ]

            if concerns:
                summary_parts.append("\nRecent concerns:")
                for c in concerns[:3]:
                    summary_parts.append(f"  - {c['content'][:80]}...")

            # Group insights by category
            by_category = {}
            for insight in insights:
                cat = insight['category']
                by_category[cat] = by_category.get(cat, 0) + 1

            if by_category:
                summary_parts.append("\nInsight breakdown:")
                for cat, count in sorted(by_category.items(), key=lambda x: -x[1]):
                    summary_parts.append(f"  - {cat}: {count}")

            return "\n".join(summary_parts)

        except Exception as e:
            return f"Error getting summary: {e}"

    def _query_ollama(self, prompt: str, timeout: int = 120) -> str:
        """Query Ollama locally"""
        response = requests.post(
            f"{self.ollama_url}/api/generate",
            json={
                "model": self.model,
                "prompt": prompt,
                "stream": False,
                "options": {
                    "temperature": 0.3,
                    "num_predict": 500,
                }
            },
            timeout=timeout
        )
        response.raise_for_status()
        return response.json().get("response", "")

    def interactive_session(self):
        """
        Run an interactive chat session.
        """
        print("=" * 60)
        print("PKA Chief of Staff - Local AI Chat")
        print("=" * 60)
        print("All processing happens locally. No data leaves this machine.")
        print("Type 'exit' or 'quit' to end the session.")
        print("Type 'search <query>' to search without AI response.")
        print("Type 'person <name>' to get a person summary.")
        print("=" * 60)
        print()

        while True:
            try:
                user_input = input("You: ").strip()

                if not user_input:
                    continue

                if user_input.lower() in ['exit', 'quit', 'q']:
                    print("\nGoodbye!")
                    break

                # Special commands
                if user_input.lower().startswith('search '):
                    query = user_input[7:]
                    results = self.search_knowledge(query)
                    print(f"\nFound {len(results)} results:")
                    for i, doc in enumerate(results[:5], 1):
                        text = doc.get('text', doc.get('content', ''))[:100]
                        source = doc.get('metadata', {}).get('source', 'unknown')
                        print(f"  {i}. [{source}] {text}...")
                    print()
                    continue

                if user_input.lower().startswith('person '):
                    name = user_input[7:]
                    summary = self.get_person_summary(name)
                    print(f"\n{summary}\n")
                    continue

                # Regular question
                print("\nAI: ", end="", flush=True)
                response = self.ask(user_input)
                print(response)
                print()

            except KeyboardInterrupt:
                print("\n\nGoodbye!")
                break
            except EOFError:
                print("\n\nGoodbye!")
                break
            except Exception as e:
                print(f"\nError: {e}\n")


# Convenience functions
def chat(question: str) -> str:
    """Quick function to ask a single question"""
    chat_instance = LocalAIChat()
    return chat_instance.ask(question)


def interactive():
    """Start interactive chat session"""
    chat_instance = LocalAIChat()
    chat_instance.interactive_session()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        # Single question mode
        question = " ".join(sys.argv[1:])
        print(chat(question))
    else:
        # Interactive mode
        interactive()
