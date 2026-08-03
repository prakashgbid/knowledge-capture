#!/usr/bin/env python3
"""
Vision Agent for PKA
Specializes in screenshot OCR and image analysis
"""

import json
import base64
from typing import Dict, List, Optional
from dataclasses import dataclass
from pathlib import Path


@dataclass
class ImageAnalysis:
    """Image analysis result"""
    description: str
    extracted_text: str
    detected_objects: List[str]
    is_diagram: bool
    is_error_message: bool
    key_information: List[str]


class VisionAgent:
    """
    Specialist agent for vision and OCR tasks.

    Uses Moondream (1.7GB) for fast image understanding.

    Capabilities:
    - Screenshot OCR (extract text)
    - Image description
    - Diagram understanding
    - Error message detection
    - UI element recognition
    """

    def __init__(self, scheduler=None, model: str = "moondream:latest"):
        self.scheduler = scheduler
        self.model = model
        self.name = "vision_agent"

    async def analyze_image(
        self,
        image_path: str,
        query: Optional[str] = None
    ) -> ImageAnalysis:
        """
        Comprehensive image analysis.

        Args:
            image_path: Path to image file
            query: Optional specific question about the image

        Returns:
            ImageAnalysis with description and extracted information
        """
        # Read and encode image
        image_data = self._load_image(image_path)
        if not image_data:
            return ImageAnalysis(
                description="Error loading image",
                extracted_text="",
                detected_objects=[],
                is_diagram=False,
                is_error_message=False,
                key_information=[]
            )

        # Generate description
        description = await self._describe_image(image_data, query)

        # Extract text (OCR)
        extracted_text = await self._extract_text(image_data)

        # Detect if error message
        is_error_message = await self._is_error_message(image_data, extracted_text)

        # Detect if diagram
        is_diagram = await self._is_diagram(description)

        # Extract key information
        key_info = await self._extract_key_information(
            description,
            extracted_text,
            is_error_message,
            is_diagram
        )

        return ImageAnalysis(
            description=description,
            extracted_text=extracted_text,
            detected_objects=[],  # Could enhance with object detection model
            is_diagram=is_diagram,
            is_error_message=is_error_message,
            key_information=key_info
        )

    async def extract_error_from_screenshot(
        self,
        image_path: str
    ) -> Optional[Dict]:
        """
        Specialized extraction for error screenshots.

        Returns:
            Dict with error type, message, stack trace if found
        """
        analysis = await self.analyze_image(image_path)

        if not analysis.is_error_message:
            return None

        # Parse error details
        prompt = f"""This screenshot contains an error message.

IMAGE DESCRIPTION: {analysis.description}

EXTRACTED TEXT:
{analysis.extracted_text}

Extract error details as JSON:
{{
  "error_type": "type of error (syntax, runtime, network, etc.)",
  "error_message": "the main error message",
  "error_code": "error code if present",
  "stack_trace": "stack trace if visible",
  "file_path": "file path if shown",
  "line_number": "line number if shown"
}}

Return ONLY valid JSON.
"""

        try:
            if self.scheduler:
                result = await self.scheduler.submit_task(
                    task_type="error_extraction",
                    model="llama3.1:8b",  # Use text model for parsing
                    prompt=prompt,
                    priority=2,  # HIGH
                    timeout=10.0
                )
            else:
                result = await self._call_llm(prompt, model="llama3.1:8b")

            return json.loads(result)

        except Exception as e:
            print(f"[{self.name}] Error extraction failed: {e}")
            return None

    async def describe_diagram(
        self,
        image_path: str
    ) -> str:
        """
        Specialized description for diagrams/architecture drawings.

        Returns:
            Detailed description of diagram components and relationships
        """
        image_data = self._load_image(image_path)
        if not image_data:
            return "Error loading diagram"

        prompt = """Describe this diagram in detail. Include:
1. Type of diagram (architecture, flowchart, sequence, etc.)
2. Main components/boxes and their labels
3. Relationships/connections between components
4. Data flow or process flow
5. Any annotations or notes

Be specific and structured."""

        return await self._describe_image(image_data, prompt)

    async def _describe_image(
        self,
        image_data: str,
        query: Optional[str] = None
    ) -> str:
        """
        Generate image description using vision model.

        Args:
            image_data: Base64 encoded image
            query: Optional specific question

        Returns:
            Image description
        """
        prompt = query if query else "Describe this image in detail."

        try:
            # Moondream uses vision model API
            result = await self._call_vision_model(image_data, prompt)
            return result

        except Exception as e:
            print(f"[{self.name}] Image description error: {e}")
            return f"Error: {e}"

    async def _extract_text(self, image_data: str) -> str:
        """
        Extract text from image (OCR).

        Args:
            image_data: Base64 encoded image

        Returns:
            Extracted text
        """
        prompt = "Extract all visible text from this image. Return only the text, maintaining structure."

        try:
            result = await self._call_vision_model(image_data, prompt)
            return result

        except Exception as e:
            print(f"[{self.name}] Text extraction error: {e}")
            return ""

    async def _is_error_message(
        self,
        image_data: str,
        extracted_text: str
    ) -> bool:
        """Check if image contains an error message"""
        # Simple heuristics first
        error_keywords = ["error", "exception", "failed", "traceback", "stack trace"]
        text_lower = extracted_text.lower()

        if any(kw in text_lower for kw in error_keywords):
            return True

        # Use vision model for confirmation
        prompt = "Does this image show an error message or exception? Answer yes or no."

        try:
            result = await self._call_vision_model(image_data, prompt)
            return "yes" in result.lower()

        except:
            return False

    async def _is_diagram(self, description: str) -> bool:
        """Check if image is a diagram"""
        diagram_keywords = [
            "diagram", "flowchart", "architecture", "graph",
            "boxes connected", "arrows", "components"
        ]
        desc_lower = description.lower()

        return any(kw in desc_lower for kw in diagram_keywords)

    async def _extract_key_information(
        self,
        description: str,
        extracted_text: str,
        is_error: bool,
        is_diagram: bool
    ) -> List[str]:
        """Extract key information from analysis"""
        key_info = []

        if is_error:
            # Extract error-related info
            for line in extracted_text.split('\n'):
                if any(kw in line.lower() for kw in ["error", "exception", "failed"]):
                    key_info.append(line.strip())

        elif is_diagram:
            # Extract diagram components
            key_info.append(f"Diagram type: {description.split('.')[0]}")

        else:
            # Extract first few meaningful lines
            lines = [l.strip() for l in extracted_text.split('\n') if l.strip()]
            key_info = lines[:5]

        return key_info

    def _load_image(self, image_path: str) -> Optional[str]:
        """
        Load and encode image to base64.

        Args:
            image_path: Path to image file

        Returns:
            Base64 encoded image or None
        """
        try:
            path = Path(image_path)
            if not path.exists():
                print(f"[{self.name}] Image not found: {image_path}")
                return None

            with open(path, 'rb') as f:
                image_bytes = f.read()

            # Encode to base64
            encoded = base64.b64encode(image_bytes).decode('utf-8')
            return encoded

        except Exception as e:
            print(f"[{self.name}] Image load error: {e}")
            return None

    async def _call_vision_model(
        self,
        image_data: str,
        prompt: str
    ) -> str:
        """
        Call Ollama vision model API.

        Args:
            image_data: Base64 encoded image
            prompt: Text prompt

        Returns:
            Model response
        """
        import aiohttp

        async with aiohttp.ClientSession() as session:
            async with session.post(
                "http://localhost:11434/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "images": [image_data],
                    "stream": False,
                    "options": {
                        "temperature": 0.3
                    }
                }
            ) as response:
                data = await response.json()
                return data.get("response", "")

    async def _call_llm(self, prompt: str, model: str) -> str:
        """Direct text LLM call (for parsing extracted data)"""
        import aiohttp

        async with aiohttp.ClientSession() as session:
            async with session.post(
                "http://localhost:11434/api/generate",
                json={
                    "model": model,
                    "prompt": prompt,
                    "stream": False,
                    "options": {
                        "temperature": 0.3
                    }
                }
            ) as response:
                data = await response.json()
                return data.get("response", "")


# Example usage
async def main():
    agent = VisionAgent()

    # Example: Analyze a screenshot (would need actual image file)
    # analysis = await agent.analyze_image("/path/to/screenshot.png")
    # print(f"Description: {analysis.description}")
    # print(f"Extracted text: {analysis.extracted_text}")
    # print(f"Is error: {analysis.is_error_message}")
    # print(f"Key info: {analysis.key_information}")

    print("Vision Agent initialized")
    print(f"Model: {agent.model}")
    print("Capabilities:")
    print("  - Screenshot OCR")
    print("  - Error detection")
    print("  - Diagram understanding")
    print("  - Image description")


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
