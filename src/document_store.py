"""Compatibility entry point for apps.diagnostics.document_store."""
import sys

from apps.diagnostics import document_store as _module

sys.modules[__name__] = _module
