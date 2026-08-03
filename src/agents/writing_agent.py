#!/usr/bin/env python3
"""
Writing Agent for PKA
Specializes in drafting emails, messages, and documentation
"""

from typing import Optional, Dict
from dataclasses import dataclass


@dataclass
class DraftedContent:
    """Drafted content result"""
    content: str
    tone: str
    confidence: float
    alternatives: list  # Alternative phrasings


class WritingAgent:
    """
    Specialist agent for writing tasks.

    Uses Llama 3.1 8B for high-quality text generation.

    Capabilities:
    - Draft emails and messages
    - Write in tech director persona
    - Adjust tone (formal, casual, technical)
    - Generate documentation
    - Summarize complex topics
    """

    PERSONA_PROMPTS = {
        "tech_director": """You are a technical director with deep expertise. You:
- Communicate clearly and concisely
- Balance technical depth with accessibility
- Focus on strategic impact, not just tactics
- Unblock teams by providing clear direction
- Make decisions backed by technical reasoning
- Acknowledge uncertainty when appropriate""",

        "teammate": """You are a helpful teammate. You:
- Use friendly, approachable language
- Offer help proactively
- Share knowledge generously
- Ask clarifying questions when needed
- Respect others' time and expertise""",

        "formal": """You are writing in a formal professional tone. You:
- Use complete sentences and proper grammar
- Avoid contractions and slang
- Maintain professional distance
- Include appropriate greetings and closings""",
    }

    def __init__(self, scheduler=None, model: str = "llama3.1:8b"):
        self.scheduler = scheduler
        self.model = model
        self.name = "writing_agent"

    async def draft_email(
        self,
        to: str,
        subject: str,
        context: Dict,
        persona: str = "tech_director",
        tone: str = "professional"
    ) -> DraftedContent:
        """
        Draft an email response.

        Args:
            to: Recipient name
            subject: Email subject
            context: Context dict with keys like 'previous_email', 'key_points', 'user_notes'
            persona: Persona to use (tech_director, teammate, formal)
            tone: Tone (professional, casual, technical)

        Returns:
            DraftedContent with email draft
        """
        persona_prompt = self.PERSONA_PROMPTS.get(persona, self.PERSONA_PROMPTS["tech_director"])

        prompt = f"""{persona_prompt}

Draft an email to {to} about: {subject}

CONTEXT:
{self._format_context(context)}

REQUIREMENTS:
- Tone: {tone}
- Include greeting and closing
- Be clear and actionable
- Keep it concise (< 200 words)

Return ONLY the email content (no subject line, no metadata).
"""

        try:
            if self.scheduler:
                result = await self.scheduler.submit_task(
                    task_type="email_draft",
                    model=self.model,
                    prompt=prompt,
                    priority=2,  # HIGH (user is waiting)
                    timeout=10.0
                )
            else:
                result = await self._call_llm(prompt)

            # Generate alternative versions
            alternatives = await self._generate_alternatives(result, persona, tone)

            return DraftedContent(
                content=result.strip(),
                tone=tone,
                confidence=0.85,  # Could be improved with actual confidence scoring
                alternatives=alternatives
            )

        except Exception as e:
            print(f"[{self.name}] Email draft error: {e}")
            return DraftedContent(
                content=f"Error generating draft: {e}",
                tone=tone,
                confidence=0.0,
                alternatives=[]
            )

    async def draft_message(
        self,
        platform: str,
        context: Dict,
        persona: str = "teammate",
        max_length: int = 280
    ) -> DraftedContent:
        """
        Draft a chat/Teams message.

        Args:
            platform: Platform (teams, slack)
            context: Context dict with 'conversation_history', 'key_points'
            persona: Persona to use
            max_length: Maximum character length

        Returns:
            DraftedContent with message draft
        """
        persona_prompt = self.PERSONA_PROMPTS.get(persona, self.PERSONA_PROMPTS["teammate"])

        prompt = f"""{persona_prompt}

Draft a {platform} message in response to this conversation.

CONTEXT:
{self._format_context(context)}

REQUIREMENTS:
- Keep it under {max_length} characters
- Conversational and direct
- Use emoji sparingly (only if appropriate)
- No greeting/closing needed (it's a chat message)

Return ONLY the message content.
"""

        try:
            if self.scheduler:
                result = await self.scheduler.submit_task(
                    task_type="message_draft",
                    model=self.model,
                    prompt=prompt,
                    priority=1,  # CRITICAL (real-time response)
                    timeout=5.0
                )
            else:
                result = await self._call_llm(prompt)

            # Trim to max length if needed
            content = result.strip()
            if len(content) > max_length:
                content = content[:max_length-3] + "..."

            return DraftedContent(
                content=content,
                tone="conversational",
                confidence=0.80,
                alternatives=[]  # Skip alternatives for real-time messages
            )

        except Exception as e:
            print(f"[{self.name}] Message draft error: {e}")
            return DraftedContent(
                content=f"Error: {e}",
                tone="conversational",
                confidence=0.0,
                alternatives=[]
            )

    async def summarize_for_executive(
        self,
        content: str,
        max_bullets: int = 5
    ) -> str:
        """
        Summarize content for executive consumption.

        Args:
            content: Long-form content to summarize
            max_bullets: Maximum number of bullet points

        Returns:
            Executive summary as markdown
        """
        prompt = f"""Summarize this content for a busy executive.

CONTENT:
{content[:2000]}

REQUIREMENTS:
- Maximum {max_bullets} bullet points
- Lead with impact/outcomes, not process
- Highlight decisions needed, blockers, risks
- Be specific (numbers, names, deadlines)
- Format as markdown with bullet points

Return ONLY the summary.
"""

        try:
            if self.scheduler:
                result = await self.scheduler.submit_task(
                    task_type="executive_summary",
                    model=self.model,
                    prompt=prompt,
                    priority=3,  # MEDIUM
                    timeout=15.0
                )
            else:
                result = await self._call_llm(prompt)

            return result.strip()

        except Exception as e:
            print(f"[{self.name}] Summary error: {e}")
            return f"Error generating summary: {e}"

    async def write_documentation(
        self,
        topic: str,
        audience: str,
        outline: Optional[str] = None
    ) -> str:
        """
        Write technical documentation.

        Args:
            topic: What to document
            audience: Target audience (developers, users, architects)
            outline: Optional outline/structure

        Returns:
            Documentation in markdown
        """
        prompt = f"""Write technical documentation about: {topic}

AUDIENCE: {audience}

{('OUTLINE:' + chr(10) + outline) if outline else ''}

REQUIREMENTS:
- Clear and structured
- Include code examples where relevant
- Explain "why" not just "how"
- Use markdown formatting
- Include a brief introduction and conclusion

Return the full documentation.
"""

        try:
            if self.scheduler:
                result = await self.scheduler.submit_task(
                    task_type="documentation",
                    model=self.model,
                    prompt=prompt,
                    priority=4,  # LOW (not urgent)
                    timeout=30.0
                )
            else:
                result = await self._call_llm(prompt)

            return result.strip()

        except Exception as e:
            print(f"[{self.name}] Documentation error: {e}")
            return f"Error generating documentation: {e}"

    async def _generate_alternatives(
        self,
        original: str,
        persona: str,
        tone: str,
        num_alternatives: int = 2
    ) -> list:
        """Generate alternative phrasings"""
        # For now, return empty list to save tokens
        # Could be implemented to generate actual alternatives
        return []

    def _format_context(self, context: Dict) -> str:
        """Format context dict for prompt"""
        lines = []
        for key, value in context.items():
            if value:
                lines.append(f"{key.upper()}: {value}")
        return "\n".join(lines)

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
                        "temperature": 0.7,
                        "top_p": 0.9
                    }
                }
            ) as response:
                data = await response.json()
                return data.get("response", "")


# Example usage
async def main():
    agent = WritingAgent()

    # Example 1: Draft email
    print("=== EMAIL DRAFT ===")
    context = {
        "previous_email": "Jean asked about the API authentication design. He's concerned about OAuth complexity.",
        "key_points": "We chose OAuth 2.0 for security and industry standard. Complexity is managed by using a library.",
        "user_notes": "Be reassuring but technical. Offer to discuss in person."
    }

    draft = await agent.draft_email(
        to="Jean",
        subject="API Authentication Approach",
        context=context,
        persona="tech_director"
    )
    print(draft.content)
    print(f"\nTone: {draft.tone}, Confidence: {draft.confidence}")

    # Example 2: Draft message
    print("\n=== TEAMS MESSAGE DRAFT ===")
    message_context = {
        "conversation_history": "Mario: I'm blocked on the OAuth integration. The library docs are unclear.",
        "key_points": "Offer to pair program. Link to better docs."
    }

    message = await agent.draft_message(
        platform="teams",
        context=message_context,
        persona="teammate",
        max_length=200
    )
    print(message.content)

    # Example 3: Executive summary
    print("\n=== EXECUTIVE SUMMARY ===")
    long_content = """
    The authentication refactoring project is 60% complete. We've migrated 12 of 20 endpoints to OAuth 2.0.
    Performance is improved by 30% due to JWT caching. However, we're blocked on the admin panel because
    it requires custom scopes that aren't in the OAuth spec. Jean and Lucas are working on a custom
    authorization layer. Estimated completion: 2 weeks. Risk: If custom auth takes longer than expected,
    we may miss the beta launch deadline by 5 days.
    """

    summary = await agent.summarize_for_executive(long_content, max_bullets=4)
    print(summary)


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
