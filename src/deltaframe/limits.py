"""Size limits shared by the recorder and the trace loader.

The recorder stops tracking new functions and call edges at the same limits the loader
enforces, so DeltaFrame never writes a trace that it would later refuse to read.
"""

from __future__ import annotations

DEFAULT_MAX_TRACE_BYTES = 256 * 1024 * 1024
MAX_FUNCTIONS = 200_000
MAX_INVOCATIONS = 5_000_000
MAX_EDGES = 1_000_000
# Text fields (paths, qualified names, labels, exception type names).
MAX_TEXT_LENGTH = 4096
# Largest integer accepted in a trace (nanosecond counters fit easily).
MAX_INT = 2**63 - 1
# Function ids listed in completeness.foreign_thread_functions.
MAX_FOREIGN_FUNCTIONS_LISTED = 1000
# Deepest JSON nesting accepted (objects and arrays). Traces and comparisons are 5 levels
# deep; the explicit limit makes the loader behave the same on every Python version instead
# of depending on the interpreter's recursion limit or stack size.
MAX_JSON_DEPTH = 64
