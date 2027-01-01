"""Stateless asset patchers that read clean baselines and write staged outputs."""

from .registry import PatchContext, PatchStage, PatchStageRegistry

__all__ = ["PatchContext", "PatchStage", "PatchStageRegistry"]
