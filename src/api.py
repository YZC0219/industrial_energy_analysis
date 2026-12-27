"""Compatibility entry point for apps.api.app."""
import sys

from apps.api import app as _module

sys.modules[__name__] = _module
