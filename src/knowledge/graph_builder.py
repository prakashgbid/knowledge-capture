#!/usr/bin/env python3
"""
Knowledge Graph Builder for PKA
Graph-based knowledge representation using NetworkX
Enables multi-hop reasoning and relationship queries
"""

import json
import os
from datetime import datetime
from typing import Dict, Any, List, Optional, Tuple
import networkx as nx


class KnowledgeGraph:
    """
    Knowledge Graph for relationship modeling and multi-hop queries.

    Uses NetworkX (100% local, no external dependencies).

    Node Types:
    - person: People (name, role, team, sentiment_score)
    - project: Projects (name, status, deadline, owner)
    - task: Tasks (description, assignee, status, priority, due_date)
    - decision: Decisions (what, when, who, rationale)
    - code: Code entities (repo, file, function, author)
    - document: Documents (title, type, author, url)
    - meeting: Meetings (title, attendees, date, summary)

    Edge Types (relationships):
    - assigned_to: Person → Task
    - mentioned_in: Person → Meeting/Chat/Email
    - blocked_by: Task → Task/Person
    - waiting_on: Person → Person/Decision
    - part_of: Task → Project
    - depends_on: Task → Task
    - blocks: Task → Task
    - reports_to: Person → Person
    - collaborates_with: Person → Person
    - discussed_in: Decision → Meeting
    - decided_in: Meeting → Decision
    - implements: Code → Task
    - fixes: Code → Task
    - relates_to: Any → Any
    """

    def __init__(self, persistence_dir: Optional[str] = None):
        self.graph = nx.DiGraph()  # Directed graph
        self.persistence_dir = persistence_dir or "data/knowledge_graph"
        os.makedirs(self.persistence_dir, exist_ok=True)

        # Load existing graph if available
        self._load_latest()

    # === Node Management ===

    def add_person(
        self,
        name: str,
        role: Optional[str] = None,
        team: Optional[str] = None,
        **attrs
    ):
        """Add or update a person node"""
        self.graph.add_node(
            name,
            type="person",
            role=role,
            team=team,
            **attrs
        )

    def add_task(
        self,
        task_id: str,
        description: str,
        assignee: Optional[str] = None,
        status: str = "open",
        priority: str = "medium",
        **attrs
    ):
        """Add or update a task node"""
        self.graph.add_node(
            task_id,
            type="task",
            description=description,
            assignee=assignee,
            status=status,
            priority=priority,
            **attrs
        )

    def add_project(
        self,
        project_id: str,
        name: str,
        status: str = "active",
        owner: Optional[str] = None,
        **attrs
    ):
        """Add or update a project node"""
        self.graph.add_node(
            project_id,
            type="project",
            name=name,
            status=status,
            owner=owner,
            **attrs
        )

    def add_meeting(
        self,
        meeting_id: str,
        title: str,
        attendees: List[str],
        date: str,
        **attrs
    ):
        """Add or update a meeting node"""
        self.graph.add_node(
            meeting_id,
            type="meeting",
            title=title,
            attendees=attendees,
            date=date,
            **attrs
        )

    def add_decision(
        self,
        decision_id: str,
        what: str,
        who: str,
        when: str,
        **attrs
    ):
        """Add or update a decision node"""
        self.graph.add_node(
            decision_id,
            type="decision",
            what=what,
            who=who,
            when=when,
            **attrs
        )

    # === Relationship Management ===

    def link(
        self,
        source: str,
        target: str,
        relationship: str,
        **attrs
    ):
        """Create a relationship between two entities"""
        self.graph.add_edge(
            source,
            target,
            relationship=relationship,
            created_at=datetime.now().isoformat(),
            **attrs
        )

    def remove_link(self, source: str, target: str):
        """Remove a relationship"""
        if self.graph.has_edge(source, target):
            self.graph.remove_edge(source, target)

    # === Query Functions ===

    def find_blocked_people(self) -> List[Tuple[str, str, str]]:
        """
        Find people who are blocked.

        Returns: List of (person, task, blocker) tuples
        """
        blocked = []
        for source, target, data in self.graph.edges(data=True):
            if data.get('relationship') == 'blocked_by':
                # source is blocked by target
                # Find who owns source
                if self.graph.nodes[source].get('type') == 'task':
                    assignee = self.graph.nodes[source].get('assignee')
                    if assignee:
                        blocked.append((assignee, source, target))
        return blocked

    def find_pending_decisions(self) -> List[Tuple[str, str, int]]:
        """
        Find decisions that people are waiting on.

        Returns: List of (decision, person_waiting, days_waiting) tuples
        """
        pending = []
        for source, target, data in self.graph.edges(data=True):
            if data.get('relationship') == 'waiting_on':
                if self.graph.nodes[target].get('type') == 'decision':
                    # Calculate days waiting
                    created = data.get('created_at', datetime.now().isoformat())
                    created_date = datetime.fromisoformat(created)
                    days = (datetime.now() - created_date).days
                    pending.append((target, source, days))
        return pending

    def analyze_collaboration(self) -> Dict[Tuple[str, str], int]:
        """
        Analyze collaboration patterns.

        Returns: Dict of (person1, person2) → interaction_count
        """
        collaboration = {}
        for source, target, data in self.graph.edges(data=True):
            rel = data.get('relationship')
            if rel == 'collaborates_with':
                pair = tuple(sorted([source, target]))
                collaboration[pair] = collaboration.get(pair, 0) + 1
        return collaboration

    def find_blocking_chain(self, task_id: str) -> List[str]:
        """
        Find the chain of dependencies for a task.

        Returns: List of task IDs in dependency order
        """
        if task_id not in self.graph:
            return []

        # Find all tasks this task depends on (recursively)
        chain = []
        visited = set()

        def traverse(node):
            if node in visited:
                return
            visited.add(node)

            # Add dependencies
            for neighbor in self.graph.successors(node):
                edge_data = self.graph[node][neighbor]
                if edge_data.get('relationship') == 'depends_on':
                    traverse(neighbor)
                    if neighbor not in chain:
                        chain.append(neighbor)

        traverse(task_id)
        return chain

    def shortest_path(self, entity1: str, entity2: str) -> List[str]:
        """Find shortest path between two entities"""
        try:
            return nx.shortest_path(self.graph, entity1, entity2)
        except nx.NetworkXNoPath:
            return []

    def get_subgraph(self, entity: str, max_depth: int = 2) -> nx.DiGraph:
        """
        Get subgraph around an entity.

        Returns: Subgraph containing entity and all nodes within max_depth hops
        """
        if entity not in self.graph:
            return nx.DiGraph()

        # Get all nodes within max_depth hops
        nodes = set([entity])
        for depth in range(max_depth):
            new_nodes = set()
            for node in nodes:
                new_nodes.update(self.graph.successors(node))
                new_nodes.update(self.graph.predecessors(node))
            nodes.update(new_nodes)

        return self.graph.subgraph(nodes).copy()

    def find_by_type(self, node_type: str) -> List[str]:
        """Find all nodes of a specific type"""
        return [
            node for node, data in self.graph.nodes(data=True)
            if data.get('type') == node_type
        ]

    def find_by_attribute(self, attr_name: str, attr_value: Any) -> List[str]:
        """Find all nodes with a specific attribute value"""
        return [
            node for node, data in self.graph.nodes(data=True)
            if data.get(attr_name) == attr_value
        ]

    def get_node_info(self, node_id: str) -> Optional[Dict[str, Any]]:
        """Get all attributes of a node"""
        if node_id not in self.graph:
            return None
        return dict(self.graph.nodes[node_id])

    def get_relationships(self, node_id: str) -> List[Dict[str, Any]]:
        """Get all relationships for a node"""
        if node_id not in self.graph:
            return []

        relationships = []

        # Outgoing edges
        for target, data in self.graph[node_id].items():
            relationships.append({
                "direction": "outgoing",
                "target": target,
                "relationship": data.get('relationship'),
                "data": data
            })

        # Incoming edges
        for source in self.graph.predecessors(node_id):
            data = self.graph[source][node_id]
            relationships.append({
                "direction": "incoming",
                "source": source,
                "relationship": data.get('relationship'),
                "data": data
            })

        return relationships

    # === Persistence ===

    def save(self, filename: Optional[str] = None):
        """Save graph to file"""
        if filename is None:
            filename = f"graph_{datetime.now().strftime('%Y%m%d_%H%M%S')}.graphml"

        filepath = os.path.join(self.persistence_dir, filename)
        nx.write_graphml(self.graph, filepath)
        print(f"[KnowledgeGraph] Saved to {filepath}")

        # Also save as "latest"
        latest_path = os.path.join(self.persistence_dir, "graph_latest.graphml")
        nx.write_graphml(self.graph, latest_path)

    def _load_latest(self):
        """Load the latest saved graph"""
        latest_path = os.path.join(self.persistence_dir, "graph_latest.graphml")
        if os.path.exists(latest_path):
            try:
                self.graph = nx.read_graphml(latest_path)
                print(f"[KnowledgeGraph] Loaded from {latest_path}")
                print(f"  Nodes: {self.graph.number_of_nodes()}")
                print(f"  Edges: {self.graph.number_of_edges()}")
            except Exception as e:
                print(f"[KnowledgeGraph] Error loading graph: {e}")

    def get_stats(self) -> Dict[str, Any]:
        """Get graph statistics"""
        # Count nodes by type
        type_counts = {}
        for node, data in self.graph.nodes(data=True):
            node_type = data.get('type', 'unknown')
            type_counts[node_type] = type_counts.get(node_type, 0) + 1

        # Count edges by relationship
        rel_counts = {}
        for source, target, data in self.graph.edges(data=True):
            rel = data.get('relationship', 'unknown')
            rel_counts[rel] = rel_counts.get(rel, 0) + 1

        return {
            "total_nodes": self.graph.number_of_nodes(),
            "total_edges": self.graph.number_of_edges(),
            "nodes_by_type": type_counts,
            "edges_by_relationship": rel_counts
        }


# Example usage
def main():
    graph = KnowledgeGraph()

    # Add people
    graph.add_person("Mario", role="Tech Lead", team="API")
    graph.add_person("Lucas", role="Developer", team="API")
    graph.add_person("Jean", role="Manager", team="API")

    # Add tasks
    graph.add_task("task-1", "Fix OAuth bug", assignee="Mario", priority="high")
    graph.add_task("task-2", "Review PR", assignee="Lucas", priority="medium")

    # Add relationships
    graph.link("Mario", "task-1", "assigned_to")
    graph.link("Lucas", "task-2", "assigned_to")
    graph.link("task-1", "Jean", "blocked_by", reason="Waiting for approval")
    graph.link("Mario", "Lucas", "collaborates_with")

    # Query
    print("\n=== BLOCKED PEOPLE ===")
    blocked = graph.find_blocked_people()
    for person, task, blocker in blocked:
        print(f"{person} blocked on {task} by {blocker}")

    print("\n=== GRAPH STATS ===")
    print(json.dumps(graph.get_stats(), indent=2))

    # Save
    graph.save()


if __name__ == "__main__":
    main()
