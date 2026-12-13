"""Loop Studio zero-Pydantic Silicon Code-Agent backend (v2).

The legacy ``backend/`` package is preserved and can still be selected with
``LOOP_BACKEND=legacy`` (or ``agent_backend: "legacy"`` in the UI).
"""

from .code_agent import SYSTEM_PROMPT, run_silicon_agent
from .failure_memory import FailureMemory
from .llm_client import ModelConfig, ResilientLLMClient, extract_json_lenient
from .silicon_dsl import SiliconCell, render_svg_preview

__all__ = [
    "SYSTEM_PROMPT",
    "run_silicon_agent",
    "FailureMemory",
    "ModelConfig",
    "ResilientLLMClient",
    "extract_json_lenient",
    "SiliconCell",
    "render_svg_preview",
]
