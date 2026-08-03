#!/usr/bin/env python3
"""
Code Agent for PKA
Specializes in code review, bug analysis, and architecture recommendations
"""

import json
from typing import Dict, List, Optional
from dataclasses import dataclass


@dataclass
class CodeReview:
    """Code review result"""
    summary: str
    issues: List[Dict]  # [{"type": "bug|style|arch", "line": int, "severity": str, "description": str}]
    suggestions: List[str]
    complexity_score: int  # 1-10
    security_concerns: List[str]


@dataclass
class BugAnalysis:
    """Bug analysis result"""
    root_cause: str
    affected_components: List[str]
    suggested_fixes: List[str]
    similar_issues: List[str]  # Historical similar bugs


class CodeAgent:
    """
    Specialist agent for code-related tasks.

    Uses CodeLlama 13B for code understanding.

    Capabilities:
    - Code review (PRs, commits)
    - Bug analysis from error logs
    - Architecture recommendations
    - Code smell detection
    - Security vulnerability scanning
    """

    def __init__(self, scheduler=None, model: str = "codellama:13b"):
        self.scheduler = scheduler
        self.model = model
        self.name = "code_agent"

    async def review_code(
        self,
        code: str,
        language: str,
        context: Optional[str] = None
    ) -> CodeReview:
        """
        Comprehensive code review.

        Args:
            code: Code to review
            language: Programming language
            context: Additional context (PR description, related files)

        Returns:
            CodeReview with issues and suggestions
        """
        prompt = f"""You are an expert code reviewer. Review this {language} code and provide detailed feedback.

CODE:
```{language}
{code[:3000]}  # Limit to prevent token overflow
```

{f'CONTEXT: {context}' if context else ''}

Provide a JSON response with:
{{
  "summary": "Brief overview of the code quality",
  "issues": [
    {{"type": "bug|style|architecture", "line": <line_number>, "severity": "critical|high|medium|low", "description": "..."}}
  ],
  "suggestions": ["Improvement suggestion 1", "..."],
  "complexity_score": 1-10,
  "security_concerns": ["Security issue 1", "..."]
}}

Focus on:
1. Logic bugs and edge cases
2. Performance issues
3. Security vulnerabilities (SQL injection, XSS, etc.)
4. Code style and readability
5. Architectural concerns

Return ONLY valid JSON.
"""

        try:
            if self.scheduler:
                result = await self.scheduler.submit_task(
                    task_type="code_review",
                    model=self.model,
                    prompt=prompt,
                    priority=3,  # MEDIUM
                    timeout=30.0
                )
            else:
                # Direct call for testing
                result = await self._call_llm(prompt)

            # Parse JSON response
            review_data = json.loads(result)

            return CodeReview(
                summary=review_data.get("summary", ""),
                issues=review_data.get("issues", []),
                suggestions=review_data.get("suggestions", []),
                complexity_score=review_data.get("complexity_score", 5),
                security_concerns=review_data.get("security_concerns", [])
            )

        except Exception as e:
            print(f"[{self.name}] Code review error: {e}")
            return CodeReview(
                summary=f"Error during review: {e}",
                issues=[],
                suggestions=[],
                complexity_score=5,
                security_concerns=[]
            )

    async def analyze_bug(
        self,
        error_log: str,
        code_context: Optional[str] = None,
        stack_trace: Optional[str] = None
    ) -> BugAnalysis:
        """
        Analyze a bug from error logs and code context.

        Args:
            error_log: Error message/log
            code_context: Relevant code snippet
            stack_trace: Full stack trace if available

        Returns:
            BugAnalysis with root cause and suggested fixes
        """
        prompt = f"""You are an expert debugger. Analyze this error and provide root cause analysis.

ERROR LOG:
{error_log[:1000]}

{('CODE CONTEXT:' + chr(10) + code_context[:1500]) if code_context else ''}

{('STACK TRACE:' + chr(10) + stack_trace[:1000]) if stack_trace else ''}

Provide a JSON response with:
{{
  "root_cause": "Clear explanation of what caused this error",
  "affected_components": ["Component 1", "Component 2"],
  "suggested_fixes": [
    "Fix option 1 with code example",
    "Fix option 2 with code example"
  ],
  "similar_issues": ["Similar historical issue patterns"]
}}

Return ONLY valid JSON.
"""

        try:
            if self.scheduler:
                result = await self.scheduler.submit_task(
                    task_type="bug_analysis",
                    model=self.model,
                    prompt=prompt,
                    priority=2,  # HIGH
                    timeout=30.0
                )
            else:
                result = await self._call_llm(prompt)

            # Parse JSON response
            analysis_data = json.loads(result)

            return BugAnalysis(
                root_cause=analysis_data.get("root_cause", "Unknown"),
                affected_components=analysis_data.get("affected_components", []),
                suggested_fixes=analysis_data.get("suggested_fixes", []),
                similar_issues=analysis_data.get("similar_issues", [])
            )

        except Exception as e:
            print(f"[{self.name}] Bug analysis error: {e}")
            return BugAnalysis(
                root_cause=f"Error during analysis: {e}",
                affected_components=[],
                suggested_fixes=[],
                similar_issues=[]
            )

    async def recommend_architecture(
        self,
        requirements: str,
        constraints: Optional[str] = None,
        current_architecture: Optional[str] = None
    ) -> str:
        """
        Provide architecture recommendations.

        Args:
            requirements: System requirements
            constraints: Technical constraints
            current_architecture: Current architecture description

        Returns:
            Architecture recommendation with rationale
        """
        prompt = f"""You are a software architect. Provide architecture recommendations for this system.

REQUIREMENTS:
{requirements}

{f'CONSTRAINTS: {constraints}' if constraints else ''}

{f'CURRENT ARCHITECTURE: {current_architecture}' if current_architecture else ''}

Provide recommendations covering:
1. System components and their responsibilities
2. Communication patterns (APIs, events, etc.)
3. Data flow and storage
4. Scalability considerations
5. Security considerations
6. Technology choices with rationale

Format as clear, structured markdown.
"""

        try:
            if self.scheduler:
                result = await self.scheduler.submit_task(
                    task_type="architecture_recommendation",
                    model=self.model,
                    prompt=prompt,
                    priority=3,  # MEDIUM
                    timeout=45.0
                )
            else:
                result = await self._call_llm(prompt)

            return result

        except Exception as e:
            print(f"[{self.name}] Architecture recommendation error: {e}")
            return f"Error generating recommendation: {e}"

    async def detect_code_smells(
        self,
        code: str,
        language: str
    ) -> List[Dict]:
        """
        Detect code smells and anti-patterns.

        Returns:
            List of detected code smells with descriptions
        """
        prompt = f"""Analyze this {language} code for code smells and anti-patterns.

CODE:
```{language}
{code[:2000]}
```

Identify:
1. Long methods/functions (> 50 lines)
2. Duplicate code
3. Large classes (too many responsibilities)
4. Long parameter lists
5. Feature envy (methods using more from other classes)
6. Data clumps
7. Primitive obsession
8. Switch statements (should be polymorphism)

Return JSON array:
[
  {{"smell": "Long Method", "location": "function_name", "description": "...", "refactoring": "Extract method"}}
]

Return ONLY valid JSON array.
"""

        try:
            if self.scheduler:
                result = await self.scheduler.submit_task(
                    task_type="code_smell_detection",
                    model=self.model,
                    prompt=prompt,
                    priority=4,  # LOW
                    timeout=20.0
                )
            else:
                result = await self._call_llm(prompt)

            return json.loads(result)

        except Exception as e:
            print(f"[{self.name}] Code smell detection error: {e}")
            return []

    async def _call_llm(self, prompt: str) -> str:
        """Direct LLM call (for testing without scheduler)"""
        import aiohttp

        async with aiohttp.ClientSession() as session:
            async with session.post(
                "http://localhost:11434/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "stream": False,
                    "options": {
                        "temperature": 0.3,  # Lower for more deterministic code analysis
                        "top_p": 0.9
                    }
                }
            ) as response:
                data = await response.json()
                return data.get("response", "")


# Example usage
async def main():
    agent = CodeAgent()

    # Example 1: Code review
    code = """
def process_user_input(user_input):
    result = eval(user_input)  # Security issue: arbitrary code execution
    query = "SELECT * FROM users WHERE name = '" + result + "'"  # SQL injection
    return query
"""

    print("=== CODE REVIEW ===")
    review = await agent.review_code(code, "python", context="User input processing function")
    print(f"Summary: {review.summary}")
    print(f"Issues: {json.dumps(review.issues, indent=2)}")
    print(f"Security concerns: {review.security_concerns}")

    # Example 2: Bug analysis
    error_log = """
Traceback (most recent call last):
  File "app.py", line 42, in process_request
    user = users[user_id]
KeyError: 'user_123'
"""

    code_context = """
def process_request(user_id):
    users = get_users()  # Returns dict of active users
    user = users[user_id]  # May not exist
    return user.name
"""

    print("\n=== BUG ANALYSIS ===")
    analysis = await agent.analyze_bug(error_log, code_context=code_context)
    print(f"Root cause: {analysis.root_cause}")
    print(f"Suggested fixes: {json.dumps(analysis.suggested_fixes, indent=2)}")


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
