"""Context engineering plane.

Two abstractions, both host-native (no second model API bill):

* :mod:`uloop.context.variables` — *context as a variable*. Large artifacts
  (file dumps, test output, logs, research notes) are stored once, addressed by
  a ``@ctx:name`` handle, and sliced on demand instead of being pasted into
  every prompt.
* :mod:`uloop.context.files` — *durable context files*. Supplemental prompts,
  project instructions and reusable notes that live in the repo, are selected
  by scope, and improve through small evidence-backed edits
  (:mod:`uloop.context.learn`).
"""

from uloop.context.files import (
    ContextFile,
    compose_context_block,
    load_context_files,
    select_context_files,
    write_context_file,
)
from uloop.context.learn import ContextEdit, apply_edits, propose_edits, read_journal
from uloop.context.variables import HANDLE_RE, ContextLedger, ContextVar, parse_handles

__all__ = [
    "HANDLE_RE",
    "ContextEdit",
    "ContextFile",
    "ContextLedger",
    "ContextVar",
    "apply_edits",
    "compose_context_block",
    "load_context_files",
    "parse_handles",
    "propose_edits",
    "read_journal",
    "select_context_files",
    "write_context_file",
]
