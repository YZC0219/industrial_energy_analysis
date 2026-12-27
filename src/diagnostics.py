"""Compatibility entry point for apps.diagnostics.service."""
import sys

from apps.diagnostics import service as _module

sys.modules[__name__] = _module
