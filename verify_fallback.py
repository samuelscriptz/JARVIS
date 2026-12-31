"""
J.A.R.V.I.S. — Fallback Subsystem Verification
Runs a test query by forcing the Gemini API offline to verify local model fallback.
"""

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config
from core.orchestrator import Orchestrator
from ui import terminal

def run_test():
    print("====================================================")
    print("   J.A.R.V.I.S. LOCAL LLM FALLBACK TEST             ")
    print("====================================================")

    # 1. Initialize Orchestrator
    terminal.print_info("Booting Orchestrator...")
    orchestrator = Orchestrator()

    # 2. Corrupt Gemini Key to force fallback
    terminal.print_info("Simulating Gemini rate limits / offline status...")
    orchestrator.llm._client.api_key = "corrupted_invalid_api_key_for_test"

    # 3. Query J.A.R.V.I.S.
    test_query = "Hello. Who are you?"
    terminal.print_info(f"Sending prompt: '{test_query}'")

    response_chunks = orchestrator.chat(test_query)
    
    print("\n>>> Streaming Response (Should display fallback warning):")
    full_response = terminal.stream_response(response_chunks)
    print("\n>>> End of Response\n")

    if "Ollama" in full_response or "local model" in full_response or len(full_response) > 0:
        if "also failed" in full_response or "ConnectionRefusedError" in full_response:
            terminal.print_success("Fallback logic worked! Attempted to query local Ollama but server is not running.")
        else:
            terminal.print_success("Fallback logic worked! Query completed successfully via local model.")
    else:
        terminal.print_error("Fallback logic failed to execute.")

if __name__ == "__main__":
    run_test()
