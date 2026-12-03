"""Assemble the instruction, metadata snapshot, and question into chat messages."""

from .builder import Prompt, PromptError, build_prompt

__all__ = ["Prompt", "PromptError", "build_prompt"]
