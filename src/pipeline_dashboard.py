"""Compatibility entry point for apps.diagnostics.pipeline_dashboard."""
import sys

from apps.diagnostics import pipeline_dashboard as _module

sys.modules[__name__] = _module
