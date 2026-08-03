#!/usr/bin/env python3
"""
Memory Agent for PKA
Specializes in RAG retrieval and context window management
"""

import chromadb
from typing import List, Dict, Optional
from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass
class RetrievedContext:
    """Retrieved context from memory"""
    documents: List[str]
    metadatas: List[Dict]
    relevance_scores: List[float]
    context_summary: str


class MemoryAgent:
    """
    Specialist agent for memory and context retrieval.

    Uses ChromaDB for vector search.

    Capabilities:
    - Semantic search across all collected data
    - Hybrid search (vector + keyword)
    - Context window optimization
    - Relevance ranking
    - Temporal filtering
    """

    def __init__(
        self,
        chroma_path: str = "data/chromadb",
        embedding_model: str = "nomic-embed-text"
    ):
        self.name = "memory_agent"
        self.embedding_model = embedding_model

        # Initialize ChromaDB client
        self.client = chromadb.PersistentClient(path=chroma_path)

        # Collections
        self.collections = {
            "meetings": self._get_or_create_collection("meetings"),
            "emails": self._get_or_create_collection("emails"),
            "chats": self._get_or_create_collection("chats"),
            "documents": self._get_or_create_collection("documents"),
            "code": self._get_or_create_collection("code"),
            "context_memory": self._get_or_create_collection("context_memory")
        }

    def _get_or_create_collection(self, name: str):
        """Get or create a ChromaDB collection"""
        try:
            return self.client.get_collection(name)
        except:
            return self.client.create_collection(
                name=name,
                metadata={"hnsw:space": "cosine"}
            )

    async def search(
        self,
        query: str,
        sources: Optional[List[str]] = None,
        limit: int = 10,
        time_filter: Optional[Dict] = None
    ) -> RetrievedContext:
        """
        Semantic search across memory.

        Args:
            query: Search query
            sources: List of source types to search (meetings, emails, etc.)
            limit: Maximum results
            time_filter: {"days_back": 7} or {"start": datetime, "end": datetime}

        Returns:
            RetrievedContext with relevant documents
        """
        # Default to all sources if not specified
        if sources is None:
            sources = list(self.collections.keys())

        all_documents = []
        all_metadatas = []
        all_scores = []

        # Search each collection
        for source in sources:
            if source not in self.collections:
                continue

            collection = self.collections[source]

            try:
                # Build where clause for time filtering
                where_clause = None
                if time_filter:
                    where_clause = self._build_time_filter(time_filter)

                # Query collection
                results = collection.query(
                    query_texts=[query],
                    n_results=limit,
                    where=where_clause
                )

                # Add results
                if results["documents"] and results["documents"][0]:
                    all_documents.extend(results["documents"][0])
                    all_metadatas.extend(results["metadatas"][0] if results["metadatas"] else [])
                    all_scores.extend(results["distances"][0] if results["distances"] else [])

            except Exception as e:
                print(f"[{self.name}] Error searching {source}: {e}")
                continue

        # Sort by relevance (lower distance = more relevant)
        if all_documents:
            sorted_results = sorted(
                zip(all_documents, all_metadatas, all_scores),
                key=lambda x: x[2]
            )
            all_documents, all_metadatas, all_scores = zip(*sorted_results[:limit])
            all_documents = list(all_documents)
            all_metadatas = list(all_metadatas)
            all_scores = list(all_scores)

        # Generate context summary
        context_summary = self._summarize_context(all_documents, all_metadatas)

        return RetrievedContext(
            documents=all_documents,
            metadatas=all_metadatas,
            relevance_scores=[1.0 - score for score in all_scores],  # Convert distance to similarity
            context_summary=context_summary
        )

    async def search_hybrid(
        self,
        query: str,
        keywords: List[str],
        sources: Optional[List[str]] = None,
        limit: int = 10
    ) -> RetrievedContext:
        """
        Hybrid search: semantic + keyword matching.

        Args:
            query: Semantic search query
            keywords: Exact keywords to match
            sources: Source types to search
            limit: Maximum results

        Returns:
            RetrievedContext with relevant documents
        """
        # First, do semantic search
        semantic_results = await self.search(query, sources, limit * 2)

        # Then filter by keywords
        filtered_docs = []
        filtered_metas = []
        filtered_scores = []

        for doc, meta, score in zip(
            semantic_results.documents,
            semantic_results.metadatas,
            semantic_results.relevance_scores
        ):
            # Check if any keyword is in document
            doc_lower = doc.lower()
            if any(kw.lower() in doc_lower for kw in keywords):
                filtered_docs.append(doc)
                filtered_metas.append(meta)
                filtered_scores.append(score)

                if len(filtered_docs) >= limit:
                    break

        context_summary = self._summarize_context(filtered_docs, filtered_metas)

        return RetrievedContext(
            documents=filtered_docs,
            metadatas=filtered_metas,
            relevance_scores=filtered_scores,
            context_summary=context_summary
        )

    async def get_recent_context(
        self,
        source: str,
        hours_back: int = 24,
        limit: int = 20
    ) -> List[Dict]:
        """
        Get recent items from a specific source.

        Args:
            source: Source type (meetings, emails, etc.)
            hours_back: How far back to look
            limit: Maximum results

        Returns:
            List of recent items with metadata
        """
        if source not in self.collections:
            return []

        collection = self.collections[source]

        try:
            # Calculate time threshold
            cutoff_time = datetime.now() - timedelta(hours=hours_back)

            # Query with time filter
            results = collection.query(
                query_texts=[""],  # Empty query gets recent items
                n_results=limit,
                where={"timestamp": {"$gte": cutoff_time.isoformat()}}
            )

            items = []
            if results["documents"] and results["documents"][0]:
                for doc, meta in zip(results["documents"][0], results["metadatas"][0]):
                    items.append({
                        "content": doc,
                        "metadata": meta
                    })

            return items

        except Exception as e:
            print(f"[{self.name}] Error getting recent context: {e}")
            return []

    async def find_related(
        self,
        document_id: str,
        source: str,
        limit: int = 5
    ) -> List[Dict]:
        """
        Find documents related to a specific document.

        Args:
            document_id: ID of reference document
            source: Source type
            limit: Maximum results

        Returns:
            List of related documents
        """
        if source not in self.collections:
            return []

        collection = self.collections[source]

        try:
            # Get the reference document
            result = collection.get(ids=[document_id])

            if not result["documents"]:
                return []

            ref_doc = result["documents"][0]

            # Search for similar documents
            similar = collection.query(
                query_texts=[ref_doc],
                n_results=limit + 1  # +1 because it will include itself
            )

            related = []
            if similar["documents"] and similar["documents"][0]:
                for doc, meta, dist in zip(
                    similar["documents"][0],
                    similar["metadatas"][0],
                    similar["distances"][0]
                ):
                    # Skip the reference document itself
                    if meta.get("id") == document_id:
                        continue

                    related.append({
                        "content": doc,
                        "metadata": meta,
                        "similarity": 1.0 - dist
                    })

            return related[:limit]

        except Exception as e:
            print(f"[{self.name}] Error finding related: {e}")
            return []

    def _build_time_filter(self, time_filter: Dict) -> Dict:
        """Build ChromaDB where clause for time filtering"""
        if "days_back" in time_filter:
            cutoff = datetime.now() - timedelta(days=time_filter["days_back"])
            return {"timestamp": {"$gte": cutoff.isoformat()}}

        elif "start" in time_filter and "end" in time_filter:
            return {
                "timestamp": {
                    "$gte": time_filter["start"].isoformat(),
                    "$lte": time_filter["end"].isoformat()
                }
            }

        return None

    def _summarize_context(self, documents: List[str], metadatas: List[Dict]) -> str:
        """Generate a brief summary of retrieved context"""
        if not documents:
            return "No relevant context found."

        # Count sources
        sources = {}
        for meta in metadatas:
            source = meta.get("source", "unknown")
            sources[source] = sources.get(source, 0) + 1

        source_summary = ", ".join([f"{count} {src}" for src, count in sources.items()])

        return f"Retrieved {len(documents)} items: {source_summary}"

    async def optimize_context_window(
        self,
        query: str,
        max_tokens: int = 2000,
        sources: Optional[List[str]] = None
    ) -> str:
        """
        Build optimized context within token budget.

        Args:
            query: User query to build context for
            max_tokens: Maximum token budget
            sources: Source types to search

        Returns:
            Optimized context string
        """
        # Search for relevant context
        results = await self.search(query, sources, limit=20)

        # Build context string within token budget
        context_parts = []
        estimated_tokens = 0
        tokens_per_char = 0.25  # Rough estimate

        for doc, meta in zip(results.documents, results.metadatas):
            doc_tokens = int(len(doc) * tokens_per_char)

            if estimated_tokens + doc_tokens > max_tokens:
                # Truncate this document to fit
                remaining_tokens = max_tokens - estimated_tokens
                remaining_chars = int(remaining_tokens / tokens_per_char)
                if remaining_chars > 100:  # Only add if meaningful
                    context_parts.append(f"[{meta.get('source', 'unknown')}] {doc[:remaining_chars]}...")
                break

            source = meta.get("source", "unknown")
            timestamp = meta.get("timestamp", "")
            context_parts.append(f"[{source} - {timestamp}] {doc}")
            estimated_tokens += doc_tokens

        return "\n\n".join(context_parts)


# Example usage
async def main():
    agent = MemoryAgent()

    # Example 1: Semantic search
    print("=== SEMANTIC SEARCH ===")
    results = await agent.search(
        query="authentication and OAuth implementation",
        sources=["meetings", "emails"],
        limit=5
    )
    print(f"Found {len(results.documents)} results")
    print(f"Summary: {results.context_summary}")
    if results.documents:
        print(f"\nTop result: {results.documents[0][:200]}...")

    # Example 2: Hybrid search
    print("\n=== HYBRID SEARCH ===")
    hybrid_results = await agent.search_hybrid(
        query="API design discussion",
        keywords=["OAuth", "API", "authentication"],
        limit=3
    )
    print(f"Found {len(hybrid_results.documents)} results matching keywords")

    # Example 3: Recent context
    print("\n=== RECENT CONTEXT ===")
    recent = await agent.get_recent_context(
        source="meetings",
        hours_back=48,
        limit=5
    )
    print(f"Found {len(recent)} recent meetings")

    # Example 4: Optimized context window
    print("\n=== OPTIMIZED CONTEXT ===")
    context = await agent.optimize_context_window(
        query="What's the status of the API project?",
        max_tokens=500
    )
    print(f"Built context ({len(context)} chars):")
    print(context[:300] + "...")


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
