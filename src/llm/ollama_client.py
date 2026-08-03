#!/usr/bin/env /usr/bin/python3
"""
Ollama Client for Personal Knowledge Assistant
Local LLM interaction using Ollama
"""

import json
import subprocess
import requests


class OllamaClient:
    """Simple client for Ollama API"""

    def __init__(self, model="llama3:8b", base_url="http://localhost:11434"):
        self.model = model
        self.base_url = base_url

    def is_running(self):
        """Check if Ollama server is running"""
        try:
            response = requests.get(f"{self.base_url}/api/tags", timeout=2)
            return response.status_code == 200
        except:
            return False

    def start_server(self):
        """Start Ollama server if not running"""
        if not self.is_running():
            print("Starting Ollama server...")
            subprocess.Popen(
                ["ollama", "serve"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
            import time
            time.sleep(2)

    def generate(self, prompt, system=None, temperature=0.3, max_tokens=2000):
        """Generate text completion"""
        self.start_server()

        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "temperature": temperature,
                "num_predict": max_tokens
            }
        }

        if system:
            payload["system"] = system

        try:
            response = requests.post(
                f"{self.base_url}/api/generate",
                json=payload,
                timeout=120
            )
            response.raise_for_status()
            return response.json().get("response", "")
        except requests.exceptions.RequestException as e:
            raise RuntimeError(f"Ollama request failed: {e}")

    def chat(self, messages, temperature=0.3, max_tokens=2000):
        """Chat completion with message history"""
        self.start_server()

        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": temperature,
                "num_predict": max_tokens
            }
        }

        try:
            response = requests.post(
                f"{self.base_url}/api/chat",
                json=payload,
                timeout=120
            )
            response.raise_for_status()
            return response.json().get("message", {}).get("content", "")
        except requests.exceptions.RequestException as e:
            raise RuntimeError(f"Ollama request failed: {e}")

    def list_models(self):
        """List available models"""
        try:
            response = requests.get(f"{self.base_url}/api/tags", timeout=5)
            response.raise_for_status()
            models = response.json().get("models", [])
            return [m["name"] for m in models]
        except:
            return []


if __name__ == "__main__":
    # Quick test
    client = OllamaClient()

    print("Checking Ollama connection...")
    if client.is_running():
        print("Ollama is running")
        print(f"Available models: {client.list_models()}")

        print("\nTesting generation...")
        response = client.generate("Say hello in one word.")
        print(f"Response: {response}")
    else:
        print("Ollama is not running. Start with: ollama serve")
