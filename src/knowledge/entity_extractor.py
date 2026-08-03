#!/usr/bin/env python3
"""
Entity Extraction Pipeline for PKA
Extracts structured entities from unstructured text using LLM
Populates the Knowledge Graph with entities and relationships
"""

import asyncio
import json
from typing import Dict, Any, List, Optional
from dataclasses import dataclass

from ai.task_scheduler import AITaskScheduler, AITaskPriority
from knowledge.graph_builder import KnowledgeGraph


@dataclass
class ExtractedEntity:
    """An entity extracted from text"""
    entity_type: str  # person, task, project, issue, decision
    value: str
    context: str = ""


@dataclass
class ExtractedRelationship:
    """A relationship extracted from text"""
    source: str
    relationship: str
    target: str
    confidence: float = 1.0


@dataclass
class ExtractionResult:
    """Result of entity extraction"""
    people: List[str]
    tasks: List[str]
    projects: List[str]
    issues: List[str]
    decisions: List[str]
    relationships: List[ExtractedRelationship]


class EntityExtractor:
    """
    Extract entities and relationships from unstructured text.

    Uses LLM-based NER (Named Entity Recognition) with structured prompts.

    Example Input:
    "Mario is blocked on the auth API because OAuth library isn't working.
    Lucas offered to help but is waiting for approval from Jean."

    Extracted Output:
    {
      "people": ["Mario", "Lucas", "Jean"],
      "tasks": ["auth API"],
      "issues": ["OAuth library not working"],
      "relationships": [
        {"source": "Mario", "rel": "blocked_by", "target": "auth API"},
        {"source": "auth API", "rel": "has_issue", "target": "OAuth library"},
        {"source": "Lucas", "rel": "offered_help_on", "target": "auth API"},
        {"source": "Lucas", "rel": "waiting_for", "target": "Jean"}
      ]
    }
    """

    def __init__(
        self,
        model: str = "phi3:mini",  # Fast model for extraction
        scheduler: Optional[AITaskScheduler] = None,
        graph: Optional[KnowledgeGraph] = None
    ):
        self.model = model
        self.scheduler = scheduler
        self.graph = graph or KnowledgeGraph()

    async def extract(self, text: str, source_id: Optional[str] = None) -> ExtractionResult:
        """
        Extract entities and relationships from text.

        Args:
            text: Unstructured text (meeting transcript, chat, email)
            source_id: Optional source identifier (meeting_id, email_id, etc.)

        Returns:
            ExtractionResult with entities and relationships
        """
        # Build extraction prompt
        prompt = self._build_extraction_prompt(text)

        # Call LLM
        response = await self._call_llm(prompt)

        # Parse response
        result = self._parse_extraction_response(response)

        # Optionally populate graph
        if self.graph and result:
            await self._populate_graph(result, source_id)

        return result

    def _build_extraction_prompt(self, text: str) -> str:
        """Build prompt for entity extraction"""
        prompt = f"""Extract entities and relationships from this text. Return ONLY valid JSON.

Text:
{text[:1500]}

Extract:
1. People (names mentioned)
2. Tasks/work items (what needs to be done)
3. Projects (project names)
4. Issues/problems (technical issues, blockers)
5. Decisions (decisions made)
6. Relationships (how entities relate)

Relationship types:
- assigned_to: Person → Task
- blocked_by: Person/Task → Person/Task
- waiting_for: Person → Person/Decision
- offered_help_on: Person → Task
- has_issue: Task → Issue
- part_of: Task → Project
- decided: Person → Decision

Return ONLY this JSON format:
{{
  "people": ["name1", "name2"],
  "tasks": ["task1", "task2"],
  "projects": ["project1"],
  "issues": ["issue1"],
  "decisions": ["decision1"],
  "relationships": [
    {{"source": "entity1", "rel": "relationship_type", "target": "entity2"}}
  ]
}}

JSON:"""
        return prompt

    def _parse_extraction_response(self, response: str) -> Optional[ExtractionResult]:
        """Parse LLM response into ExtractionResult"""
        try:
            # Extract JSON from response
            response = response.strip()

            # Handle markdown code blocks
            if "```json" in response:
                response = response.split("```json")[1].split("```")[0]
            elif "```" in response:
                response = response.split("```")[1].split("```")[0]

            data = json.loads(response)

            # Parse relationships
            relationships = []
            for rel_data in data.get("relationships", []):
                relationships.append(ExtractedRelationship(
                    source=rel_data.get("source", ""),
                    relationship=rel_data.get("rel", ""),
                    target=rel_data.get("target", ""),
                    confidence=rel_data.get("confidence", 1.0)
                ))

            return ExtractionResult(
                people=data.get("people", []),
                tasks=data.get("tasks", []),
                projects=data.get("projects", []),
                issues=data.get("issues", []),
                decisions=data.get("decisions", []),
                relationships=relationships
            )

        except json.JSONDecodeError as e:
            print(f"[EntityExtractor] JSON parse error: {e}")
            print(f"Response: {response[:200]}")
            return None
        except Exception as e:
            print(f"[EntityExtractor] Parse error: {e}")
            return None

    async def _populate_graph(self, result: ExtractionResult, source_id: Optional[str]):
        """Populate knowledge graph with extracted entities"""
        # Add people
        for person in result.people:
            self.graph.add_person(person)

        # Add tasks
        for task in result.tasks:
            task_id = f"task_{task.lower().replace(' ', '_')}"
            self.graph.add_task(task_id, description=task)

        # Add projects
        for project in result.projects:
            project_id = f"project_{project.lower().replace(' ', '_')}"
            self.graph.add_project(project_id, name=project)

        # Add relationships
        for rel in result.relationships:
            self.graph.link(
                rel.source,
                rel.target,
                rel.relationship,
                confidence=rel.confidence,
                source_id=source_id
            )

        # Save graph
        self.graph.save()

    async def _call_llm(self, prompt: str) -> str:
        """Call LLM via scheduler"""
        if self.scheduler:
            task_id = await self.scheduler.submit_task(
                task_type="entity_extraction",
                model=self.model,
                prompt=prompt,
                priority=AITaskPriority.MEDIUM,
                timeout=10.0
            )

            # Wait for result
            for _ in range(100):
                status = self.scheduler.get_task_status(task_id)
                if status and status["status"] == "completed":
                    return status["result"]
                await asyncio.sleep(0.1)

        return ""

    async def extract_from_meeting(
        self,
        transcript: str,
        meeting_id: str,
        metadata: Optional[Dict[str, Any]] = None
    ) -> ExtractionResult:
        """
        Extract entities from a meeting transcript.

        Args:
            transcript: Meeting transcript
            meeting_id: Meeting identifier
            metadata: Meeting metadata (title, attendees, date)

        Returns:
            ExtractionResult
        """
        # Add meeting node to graph
        if metadata and self.graph:
            self.graph.add_meeting(
                meeting_id=meeting_id,
                title=metadata.get("title", "Untitled"),
                attendees=metadata.get("attendees", []),
                date=metadata.get("date", "")
            )

        # Extract entities
        result = await self.extract(transcript, source_id=meeting_id)

        # Link entities to meeting
        if result and self.graph:
            for person in result.people:
                self.graph.link(person, meeting_id, "attended")
            for decision in result.decisions:
                decision_id = f"decision_{decision.lower().replace(' ', '_')}"
                self.graph.add_decision(
                    decision_id=decision_id,
                    what=decision,
                    who=metadata.get("attendees", ["Unknown"])[0],
                    when=metadata.get("date", "")
                )
                self.graph.link(decision_id, meeting_id, "discussed_in")

        return result


# Example usage
async def main():
    from ai.task_scheduler import AITaskScheduler

    scheduler = AITaskScheduler()
    scheduler.start()

    graph = KnowledgeGraph()
    extractor = EntityExtractor(scheduler=scheduler, graph=graph)

    # Test text
    text = """
    Mario is blocked on the auth API because OAuth library isn't working.
    Lucas offered to help but is waiting for approval from Jean.
    We decided to use JWT instead of OAuth for now.
    This is part of the Authentication Rewrite project.
    """

    result = await extractor.extract(text, source_id="meeting_20260424")

    print("=== EXTRACTED ENTITIES ===")
    print(f"People: {result.people}")
    print(f"Tasks: {result.tasks}")
    print(f"Projects: {result.projects}")
    print(f"Issues: {result.issues}")
    print(f"Decisions: {result.decisions}")

    print("\n=== RELATIONSHIPS ===")
    for rel in result.relationships:
        print(f"{rel.source} --[{rel.relationship}]--> {rel.target}")

    print("\n=== GRAPH STATS ===")
    print(json.dumps(graph.get_stats(), indent=2))

    await scheduler.stop()


if __name__ == "__main__":
    asyncio.run(main())
