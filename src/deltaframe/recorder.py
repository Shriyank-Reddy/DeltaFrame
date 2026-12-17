"""Runtime recorder built on ``sys.monitoring`` (PEP 669, Python 3.12+).

Scope (deliberately narrow for the MVP):

* trusted, synchronous Python code, recorded on the thread that started recording;
* only Python functions whose source file lives under the project ``root`` are recorded;
  the standard library, installed packages (including a virtual environment or interpreter
  that lives inside the root) and DeltaFrame itself are excluded;
* calls into C functions/builtins are not recorded individually; their time is part of the
  calling Python function's self time.

Why ``sys.monitoring`` instead of ``sys.setprofile``: it reports ``PY_UNWIND`` when a frame
exits because of an exception, so exception exits are observed directly rather than guessed
from ambiguous profiler ``return`` events. It also lets the recorder switch off events for
out-of-scope code objects (``DISABLE``), which keeps overhead low on library-heavy programs,
and it coexists with debuggers and coverage tools that use other tool ids.

No argument values, local variables, return values or exception messages are stored.
"""

from __future__ import annotations

import _thread
import contextlib
import os
import site
import sys
import sysconfig
import time
from dataclasses import dataclass, field
from types import CodeType
from typing import Any

from deltaframe.limits import MAX_EDGES, MAX_FUNCTIONS

if sys.version_info < (3, 12):  # noqa: UP036 - clear error if installed metadata is bypassed
    raise ImportError("DeltaFrame requires Python 3.12+ (sys.monitoring)")

_MON = sys.monitoring
_EV = _MON.events
_DISABLE = _MON.DISABLE
_now = time.perf_counter_ns
_get_ident = _thread.get_ident
_PACKAGE_DIR = os.path.normcase(os.path.dirname(os.path.abspath(__file__)))

# Tool ids tried in order. 2 is the conventional profiler id; 3 and 4 are unassigned.
_CANDIDATE_TOOL_IDS = (_MON.PROFILER_ID, 4, 3)
_TOOL_NAME = "deltaframe"

DEFAULT_MAX_INVOCATIONS = 250_000
_MISSING: Any = object()

# Tool ids whose per-location DISABLE marks were left in place because another tool was
# active when we stopped (resetting them would also reset that tool's DISABLE marks).
_STALE_TOOL_IDS: set[int] = set()

# Files marking a directory as a Python environment (venv/virtualenv, conda).
_ENV_MARKERS = ("pyvenv.cfg", "conda-meta")


def _norm_dir(path: str) -> str:
    return os.path.normcase(os.path.realpath(path)).rstrip("\\/") + os.sep


def _interpreter_dirs() -> tuple[str, ...]:
    """Normalized directories holding the running interpreter's library and packages."""
    dirs: set[str] = set()
    for key in ("stdlib", "platstdlib", "purelib", "platlib"):
        try:
            path = sysconfig.get_path(key)
        except (KeyError, OSError, ValueError):
            path = None
        if path:
            dirs.add(_norm_dir(path))
    with contextlib.suppress(AttributeError, OSError, ValueError):  # embedded/frozen builds
        dirs.update(_norm_dir(p) for p in site.getsitepackages())
    try:
        user = site.getusersitepackages()
    except (AttributeError, OSError, ValueError):
        user = None
    if user:
        dirs.add(_norm_dir(user))
    return tuple(sorted(dirs))


# Invocation record layout used while recording (lists are cheaper than objects in the hot path).
_I_FN, _I_PARENT, _I_DEPTH, _I_START, _I_DUR, _I_STATUS, _I_ENTRY = range(7)
# Stack frame layout.
_S_INV, _S_FN, _S_START, _S_CHILD, _S_CODE = range(5)


class RecorderError(RuntimeError):
    """Raised when instrumentation cannot be installed."""


@dataclass
class _FunctionKey:
    path: str  # POSIX path relative to the project root
    qualname: str
    first_line: int


@dataclass
class _Aggregate:
    calls: int = 0
    resumes: int = 0
    inclusive_ns: int = 0
    self_ns: int = 0
    max_depth: int = 0
    exceptions: dict[str, int] = field(default_factory=dict)


class Recorder:
    """Collects call events for code under ``root``.

    Use as a context manager around the code to record, or via :func:`record_script`.
    """

    def __init__(
        self,
        root: str | os.PathLike[str],
        max_invocations: int = DEFAULT_MAX_INVOCATIONS,
        *,
        max_functions: int = MAX_FUNCTIONS,
        max_edges: int = MAX_EDGES,
    ):
        if max_invocations < 0 or max_functions < 0 or max_edges < 0:
            raise ValueError("limits must be >= 0")
        self.root_real = os.path.realpath(root)
        self._root_prefix = os.path.normcase(self.root_real).rstrip("\\/") + os.sep
        self.max_invocations = max_invocations
        self.max_functions = max_functions
        self.max_edges = max_edges
        # Interpreter/library directories that happen to live inside the root (for example
        # a project-local .venv, or a Python installed under the project). Directories that
        # contain the root are not listed: then the user deliberately chose that location.
        self._excluded_prefixes = tuple(
            d for d in _interpreter_dirs() if d.startswith(self._root_prefix)
        )
        self._env_dir_cache: dict[str, bool] = {}

        self._code_cache: dict[CodeType, int | None] = {}
        self._file_cache: dict[str, str | None] = {}
        self._fn_index: dict[tuple[str, str, int], int] = {}
        self.functions: list[_FunctionKey] = []
        self.aggregates: list[_Aggregate] = []
        self.edges: dict[
            tuple[int, int], int
        ] = {}  # (caller_fn or -1 for root, callee_fn) -> calls

        self.invocations: list[list[Any]] = []
        self.dropped_invocations = 0
        self.stack: list[list[Any]] = []
        self._active: list[int] = []  # per-function count of activations currently on the stack

        self.stack_mismatches = 0
        self.unclosed_invocations = 0
        # Calls/resumes of in-scope functions on threads other than the recording thread.
        self.foreign_thread_events = 0
        self.foreign_functions: set[tuple[str, str]] = set()  # (path, qualname)
        # Distinct code objects not tracked because max_functions was reached.
        self.untracked_functions = 0
        # Calls not attributed to a caller->callee edge because max_edges was reached.
        self.dropped_edge_calls = 0
        self.restarted_shared_events = False

        self._thread_id: int | None = None
        self._tool_id: int | None = None
        self._t0 = 0
        self.started_ns = 0
        self.stopped_ns = 0

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if self._tool_id is not None:
            raise RecorderError("recorder already started")
        free = [t for t in _CANDIDATE_TOOL_IDS if _MON.get_tool(t) is None]
        if not free:
            raise RecorderError(
                "no free sys.monitoring tool id (another profiler or tool is active)"
            )
        # Prefer an id without stale DISABLE marks from an earlier recording. If every free
        # id is stale, re-enable events (needed for correct data); this also re-enables
        # events that other active tools had disabled, so they may see repeat callbacks.
        clean = [t for t in free if t not in _STALE_TOOL_IDS]
        tool_id = clean[0] if clean else free[0]
        if not clean:
            _MON.restart_events()
            self.restarted_shared_events = _other_tools_active(None)
            _STALE_TOOL_IDS.clear()
        _MON.use_tool_id(tool_id, _TOOL_NAME)
        self._tool_id = tool_id
        self._thread_id = _get_ident()
        try:
            reg = _MON.register_callback
            reg(tool_id, _EV.PY_START, self._on_start)
            reg(tool_id, _EV.PY_RESUME, self._on_resume)
            reg(tool_id, _EV.PY_THROW, self._on_throw)
            reg(tool_id, _EV.PY_RETURN, self._on_return)
            reg(tool_id, _EV.PY_YIELD, self._on_yield)
            reg(tool_id, _EV.PY_UNWIND, self._on_unwind)
            self._t0 = _now()
            self.started_ns = self._t0
            _MON.set_events(
                tool_id,
                _EV.PY_START
                | _EV.PY_RESUME
                | _EV.PY_THROW
                | _EV.PY_RETURN
                | _EV.PY_YIELD
                | _EV.PY_UNWIND,
            )
        except BaseException:
            self._release_tool()
            raise

    def stop(self) -> None:
        """Remove all hooks. Safe to call more than once."""
        if self._tool_id is None:
            return
        self.stopped_ns = _now()
        self._release_tool()
        # Anything still on the stack never reported an exit while we were listening.
        while self.stack:
            frame = self.stack.pop()
            self.unclosed_invocations += 1
            self._close(frame, self.stopped_ns, "unclosed", None)

    def _release_tool(self) -> None:
        tool_id = self._tool_id
        if tool_id is None:
            return
        try:
            _MON.set_events(tool_id, 0)
            for ev in (
                _EV.PY_START,
                _EV.PY_RESUME,
                _EV.PY_THROW,
                _EV.PY_RETURN,
                _EV.PY_YIELD,
                _EV.PY_UNWIND,
            ):
                _MON.register_callback(tool_id, ev, None)
        finally:
            clear = getattr(_MON, "clear_tool_id", None)  # 3.14+
            if clear is not None:
                clear(tool_id)
            _MON.free_tool_id(tool_id)
            # DISABLE marks are per tool id and survive freeing it, so the next user of this
            # id would silently miss events. restart_events() clears them, but for every
            # tool; only call it when no other tool is active, otherwise remember the id as
            # stale so a later recording picks another id or restarts then.
            if _other_tools_active(tool_id):
                _STALE_TOOL_IDS.add(tool_id)
            else:
                _MON.restart_events()
                _STALE_TOOL_IDS.clear()
            self._tool_id = None

    @property
    def active(self) -> bool:
        return self._tool_id is not None

    def __enter__(self) -> Recorder:
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()

    # ------------------------------------------------------------------ scope
    def _resolve(self, code: CodeType) -> int | None:
        try:
            return self._code_cache[code]
        except KeyError:
            pass
        fn = self._resolve_uncached(code)
        self._code_cache[code] = fn
        return fn

    def _resolve_uncached(self, code: CodeType) -> int | None:
        filename = code.co_filename
        try:
            rel = self._file_cache[filename]
        except KeyError:
            rel = self._file_cache[filename] = self._relative_path(filename)
        if rel is None:
            return None
        key = (rel, code.co_qualname, code.co_firstlineno)
        idx = self._fn_index.get(key)
        if idx is None:
            if len(self.functions) >= self.max_functions:
                self.untracked_functions += 1
                return None
            idx = len(self.functions)
            self._fn_index[key] = idx
            self.functions.append(_FunctionKey(rel, code.co_qualname, code.co_firstlineno))
            self.aggregates.append(_Aggregate())
            self._active.append(0)
        return idx

    def _relative_path(self, filename: str) -> str | None:
        """Project-relative POSIX path for an in-scope file, else None (cached per file)."""
        if not filename or filename.startswith("<"):
            return None
        try:
            real = os.path.realpath(filename)
        except (OSError, ValueError):
            return None
        cmp = os.path.normcase(real)
        if cmp == _PACKAGE_DIR or cmp.startswith(_PACKAGE_DIR + os.sep):
            return None
        if not cmp.startswith(self._root_prefix):
            return None
        if any(cmp.startswith(d) for d in self._excluded_prefixes):
            return None
        if self._inside_environment(os.path.dirname(cmp)):
            return None
        # Identity uses the path relative to the root, with its on-disk case and "/"
        # separators, so two checkouts of the same project produce the same ids.
        return os.path.relpath(real, self.root_real).replace(os.sep, "/")

    def _inside_environment(self, directory: str) -> bool:
        """True if ``directory`` (normalized, under the root) is in a Python environment.

        Walks up to, but not including, the root looking for environment markers such as
        ``pyvenv.cfg``. This catches project-local virtual environments that are not the
        running interpreter (for example ``.tox/py312`` or a second ``.venv``) without
        relying on folder names.
        """
        cache = self._env_dir_cache
        pending: list[str] = []
        result = False
        d = directory
        while d.startswith(self._root_prefix):
            if d in cache:
                result = cache[d]
                break
            pending.append(d)
            d = os.path.dirname(d)
        # Evaluate from the outermost unchecked directory inwards; inherit a positive result.
        for path in reversed(pending):
            if not result:
                try:
                    result = any(os.path.exists(os.path.join(path, m)) for m in _ENV_MARKERS)
                except (OSError, ValueError):
                    result = False
            cache[path] = result
        return result

    # ------------------------------------------------------------------ callbacks
    def _foreign(self, code: CodeType) -> Any:
        """Event from another thread: count in-scope functions, disable the rest.

        Functions first seen on another thread are not added to the recorded functions
        (they did not run on the recorded thread); they are only listed by name.
        """
        fn = self._code_cache.get(code, _MISSING)
        if fn is None:
            return _DISABLE
        if fn is _MISSING:
            filename = code.co_filename
            try:
                rel = self._file_cache[filename]
            except KeyError:
                rel = self._file_cache[filename] = self._relative_path(filename)
            if rel is None:
                self._code_cache[code] = None
                return _DISABLE
            key = (rel, code.co_qualname)
        else:
            f = self.functions[fn]
            key = (f.path, f.qualname)
        self.foreign_thread_events += 1
        self.foreign_functions.add(key)
        return None

    def _foreign_exit(self, code: CodeType) -> Any:
        return _DISABLE if self._code_cache.get(code, _MISSING) is None else None

    def _on_start(self, code: CodeType, offset: int) -> Any:
        if _get_ident() != self._thread_id:
            return self._foreign(code)
        fn = self._resolve(code)
        if fn is None:
            return _DISABLE
        self._enter(fn, code, "call")
        return None

    def _on_resume(self, code: CodeType, offset: int) -> Any:
        if _get_ident() != self._thread_id:
            return self._foreign(code)
        fn = self._resolve(code)
        if fn is None:
            return _DISABLE
        self._enter(fn, code, "resume")
        return None

    def _on_throw(self, code: CodeType, offset: int, exc: BaseException) -> None:
        # Non-local event: cannot be disabled per location.
        if _get_ident() != self._thread_id:
            return
        fn = self._resolve(code)
        if fn is not None:
            self._enter(fn, code, "throw")

    def _on_return(self, code: CodeType, offset: int, retval: object) -> Any:
        if _get_ident() != self._thread_id:
            return self._foreign_exit(code)
        if self._resolve(code) is None:
            return _DISABLE
        self._exit(code, "return", None)
        return None

    def _on_yield(self, code: CodeType, offset: int, retval: object) -> Any:
        if _get_ident() != self._thread_id:
            return self._foreign_exit(code)
        if self._resolve(code) is None:
            return _DISABLE
        self._exit(code, "yield", None)
        return None

    def _on_unwind(self, code: CodeType, offset: int, exc: BaseException) -> None:
        if _get_ident() != self._thread_id:
            return
        if self._resolve(code) is None:
            return
        if isinstance(exc, GeneratorExit):
            # gen.close() (explicit, or when an unfinished generator is collected) is normal
            # control flow, not a failure: record the segment as "closed", not an exception.
            self._exit(code, "closed", None)
            return
        # Only the exception *type* is kept; messages can contain sensitive data.
        etype = type(exc)
        name = etype.__qualname__
        module = etype.__module__
        if module and module != "builtins":
            name = f"{module}.{name}"
        self._exit(code, "exception", name)

    # ------------------------------------------------------------------ bookkeeping
    def _enter(self, fn: int, code: CodeType, entry: str) -> None:
        stack = self.stack
        depth = len(stack)
        if stack:
            parent = stack[-1]
            parent_inv = parent[_S_INV]
            parent_fn = parent[_S_FN]
        else:
            parent_inv = None
            parent_fn = -1
        start = _now()
        if len(self.invocations) < self.max_invocations:
            inv = len(self.invocations)
            self.invocations.append([fn, parent_inv, depth, start - self._t0, None, None, entry])
        else:
            inv = -1
            self.dropped_invocations += 1
        agg = self.aggregates[fn]
        if entry == "call":
            agg.calls += 1
            edge = (parent_fn, fn)
            edges = self.edges
            n = edges.get(edge)
            if n is not None:
                edges[edge] = n + 1
            elif len(edges) < self.max_edges:
                edges[edge] = 1
            else:
                self.dropped_edge_calls += 1
        else:
            agg.resumes += 1
        if depth > agg.max_depth:
            agg.max_depth = depth
        self._active[fn] += 1
        stack.append([inv, fn, start, 0, code])

    def _exit(self, code: CodeType, status: str, exc_name: str | None) -> None:
        now = _now()
        stack = self.stack
        if not stack:
            self.stack_mismatches += 1
            return
        if stack[-1][_S_CODE] is not code:
            # Recover by unwinding to the nearest matching frame, if any.
            for i in range(len(stack) - 2, -1, -1):
                if stack[i][_S_CODE] is code:
                    while len(stack) > i + 1:
                        self.stack_mismatches += 1
                        self._close(stack.pop(), now, "unclosed", None)
                    break
            else:
                self.stack_mismatches += 1
                return
        self._close(stack.pop(), now, status, exc_name)

    def _close(self, frame: list[Any], now: int, status: str, exc_name: str | None) -> None:
        inv, fn, start, child_ns = frame[_S_INV], frame[_S_FN], frame[_S_START], frame[_S_CHILD]
        dur = now - start
        if dur < 0:  # perf_counter_ns is monotonic; defensive only
            dur = 0
        if inv >= 0:
            rec = self.invocations[inv]
            rec[_I_DUR] = dur
            rec[_I_STATUS] = status
        agg = self.aggregates[fn]
        self._active[fn] -= 1
        if self._active[fn] == 0:
            # Count inclusive time only for the outermost activation so recursion
            # is not double counted (same convention as cProfile's cumulative time).
            agg.inclusive_ns += dur
        agg.self_ns += max(dur - child_ns, 0)
        if status == "exception" and exc_name is not None:
            agg.exceptions[exc_name] = agg.exceptions.get(exc_name, 0) + 1
        if self.stack:
            self.stack[-1][_S_CHILD] += dur


def _other_tools_active(own: int | None) -> bool:
    """True if a sys.monitoring tool id other than ``own`` is in use."""
    return any(_MON.get_tool(t) is not None for t in range(6) if t != own)
