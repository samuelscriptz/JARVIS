"""
J.A.R.V.I.S. — Voice Subsystem Tester
Run this script to test your Text-to-Speech (TTS) and Speech-to-Text (STT) modules.
"""

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config
from voice import tts
from voice import stt
from ui import terminal

def run_test():
    print("====================================================")
    print("       J.A.R.V.I.S. VOICE TEST CONSOLE              ")
    print("====================================================")

    # 1. Check TTS
    terminal.print_info("Testing Text-to-Speech (TTS)...")
    test_phrase = "Hello. All subsystems are online. Voice output is functioning."
    
    # Check if using ElevenLabs or offline
    if config.ELEVENLABS_API_KEY:
        terminal.print_info(f"Using ElevenLabs Key: {config.ELEVENLABS_API_KEY[:8]}...")
    else:
        terminal.print_info("ElevenLabs key is not set. Using offline pyttsx3 voice engine.")

    success = tts.speak(test_phrase)
    if success:
        terminal.print_success("TTS test completed (audio should have played).")
    else:
        terminal.print_error("TTS playback failed.")

    # 2. Check STT
    print("\n----------------------------------------------------")
    terminal.print_info("Testing Speech-to-Text (STT)...")
    if not stt.is_available():
        terminal.print_error("STT module is not available (SpeechRecognition library missing).")
        return

    terminal.print_info("Microphone is ready. I will listen for 5 seconds.")
    print(">>> SPEAK NOW...")
    
    heard = stt.listen(timeout=5)
    
    if heard:
        terminal.print_success(f"STT test succeeded! I heard:")
        print(f"\n   \" {heard} \"\n")
        
        # Speak back what we heard
        tts.speak(f"I heard you say: {heard}")
    else:
        terminal.print_warning("STT didn't capture any speech. Ensure your microphone is connected and configured.")

if __name__ == "__main__":
    run_test()
