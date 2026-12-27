"""Compatibility entry point for apps.diagnostics.real_plant."""
import sys

from apps.diagnostics import real_plant as _module

sys.modules[__name__] = _module
