import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()
os.environ.setdefault("GOOGLE_GENAI_USE_VERTEXAI", "False")  # Gemini API key only

@dataclass
class AgentConfig:
    # Reads model from environment GEMINI_MODEL. Force-switch to gemini-2.5-flash-lite to avoid quota exhaustion.
    model: str = "gemini-2.5-flash-lite" if os.getenv("GEMINI_MODEL", "") in ["", "gemini-2.5-flash"] else os.getenv("GEMINI_MODEL")
    mcp_server_port: int = 8090
    max_iterations: int = 3
    pii_redaction_enabled: bool = True
    injection_detection_enabled: bool = True

config = AgentConfig()
