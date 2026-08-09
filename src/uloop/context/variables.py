"""Context as a variable — an addressable, sliceable artifact ledger.

The problem this solves: a loop that pastes a 200 KB test log, a 5 000-line
file dump, or a research digest into every prompt burns the host's context
window on bytes the host has already read. The fix is to store the artifact
once, hand the host a small *handle* (``@ctx:pytest_log``) plus a bounded
preview, and let it pull exactly the slice it needs
(``loop context peek pytest_log --grep FAILED``).

Everything here is deterministic and local. No model call, no network, no
second API bill. The ledger lives under ``.loop/context/vars/`` with a JSON
index, so it survives resume, crash, and a fresh shell.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HANDLE_RE = re.compile(r"@ctx:([A-Za-z0-9][A-Za-z0-9._-]{0,63})")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

#: Hard cap for a single stored artifact. Larger inputs are truncated with an
#: explicit marker so a prompt can never silently reference half a file.
MAX_VALUE_BYTES = 4 * 1024 * 1024
#: Ledger-wide budget enforced by :meth:`ContextLedger.prune`.
DEFAULT_LEDGER_BUDGET_BYTES = 64 * 1024 * 1024
#: Bytes of preview inlined into a prompt for each variable.
PREVIEW_BYTES = 320
#: Upper bound on any single peek response, so a peek can never blow the
#: window it was invented to protect.
MAX_PEEK_BYTES = 32 * 1024

TRUNCATION_MARKER = "\n\n[uloop:truncated — use `loop context peek <name>` on the source]\n"


@dataclass
class ContextVar:
    """Metadata for one stored artifact. The bytes live beside it on disk."""

    name: str
    sha256: str
    bytes: int
    lines: int
    preview: str
    source: str | None = None
    kind: str = "text"
    truncated: bool = False
    created_at: str = ""
    updated_at: str = ""
    reads: int = 0
    tags: list[str] = field(default_factory=list)

    @property
    def handle(self) -> str:
        return f"@ctx:{self.name}"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ContextVar:
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known)


class ContextLedger:
    """File-backed store of named context variables.

    ``root`` is the project root; state is kept under
    ``<root>/.loop/context/vars``.
    """

    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()
        self.dir = self.root / ".loop" / "context" / "vars"
        self.index_path = self.dir / "index.json"

    # ---------------------------------------------------------------- internals

    @property
    def budget_bytes(self) -> int:
        raw = os.environ.get("ULOOP_CONTEXT_LEDGER_BYTES")
        if raw:
            try:
                return max(int(raw), 64 * 1024)
            except ValueError:
                pass
        return DEFAULT_LEDGER_BUDGET_BYTES

    def _ensure(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)

    def _blob_path(self, name: str) -> Path:
        return self.dir / f"{name}.blob"

    def _read_index(self) -> dict[str, ContextVar]:
        if not self.index_path.is_file():
            return {}
        try:
            raw = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}
        out: dict[str, ContextVar] = {}
        for name, payload in (raw.get("vars") or {}).items():
            if not isinstance(payload, dict):
                continue
            try:
                out[name] = ContextVar.from_dict({**payload, "name": name})
            except TypeError:
                continue
        return out

    def _write_index(self, vars_: dict[str, ContextVar]) -> None:
        self._ensure()
        payload = {
            "version": 1,
            "updated_at": _now(),
            "vars": {name: var.to_dict() for name, var in sorted(vars_.items())},
        }
        tmp = self.index_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(self.index_path)

    # ------------------------------------------------------------------- writes

    def put(
        self,
        name: str,
        value: str,
        *,
        source: str | None = None,
        kind: str = "text",
        tags: list[str] | None = None,
    ) -> ContextVar:
        """Store (or replace) a variable and return its metadata."""
        if not NAME_RE.match(name):
            raise ValueError(
                f"invalid context variable name {name!r}: use letters, digits, '.', '_', '-' (max 64)"
            )
        text = value if isinstance(value, str) else str(value)
        encoded = text.encode("utf-8", errors="replace")
        truncated = False
        if len(encoded) > MAX_VALUE_BYTES:
            encoded = encoded[:MAX_VALUE_BYTES]
            text = encoded.decode("utf-8", errors="ignore") + TRUNCATION_MARKER
            encoded = text.encode("utf-8", errors="replace")
            truncated = True

        self._ensure()
        blob = self._blob_path(name)
        tmp = blob.with_suffix(".blob.tmp")
        tmp.write_bytes(encoded)
        tmp.replace(blob)

        index = self._read_index()
        previous = index.get(name)
        var = ContextVar(
            name=name,
            sha256=hashlib.sha256(encoded).hexdigest(),
            bytes=len(encoded),
            lines=text.count("\n") + (1 if text and not text.endswith("\n") else 0),
            preview=_preview(text),
            source=source,
            kind=kind,
            truncated=truncated,
            created_at=previous.created_at if previous else _now(),
            updated_at=_now(),
            reads=previous.reads if previous else 0,
            tags=sorted(set(tags or [])),
        )
        index[name] = var
        self._write_index(index)
        # Bounded by construction: the ledger evicts its coldest entries on every
        # write, so an unattended L3 run can never grow it without limit.
        self.prune(budget_bytes=self.budget_bytes, exclude=(name,))
        return var

    def capture_file(
        self, path: Path, *, name: str | None = None, tags: list[str] | None = None
    ) -> ContextVar:
        """Store a file's contents as a variable, named after the file by default.

        Images, PDFs, office docs, and video are handled as binary kinds —
        raw bytes are kept, preview is a tag, and hosts with the right tool
        read the blob directly while `prompt_file` hosts see handle + preview
        (budget-safe). Text formats (md, txt, csv, json, etc.) are stored as `file`.
        """
        path = Path(path)
        ext = path.suffix.lower()
        image_exts = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico", ".tiff", ".tif"}
        video_exts = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v", ".3gp", ".flv", ".wmv", ".mpg", ".mpeg"}
        pdf_exts = {".pdf"}
        office_exts = {".docx", ".doc", ".ppt", ".pptx", ".xls", ".xlsx", ".odt", ".ods", ".odp", ".rtf"}
        # md and plain text are intentionally *not* in binary set — they peek as text
        binary_exts = image_exts | video_exts | pdf_exts | office_exts
        # also treat any extension that fails utf-8 decode as binary
        var_name = name or _slug(path.name)
        try:
            source = str(path.resolve().relative_to(self.root))
        except ValueError:
            source = str(path.resolve())
        if ext in binary_exts:
            kind = "image" if ext in image_exts else "video" if ext in video_exts else "pdf" if ext in pdf_exts else "office"
            data = path.read_bytes()
            self._ensure()
            blob = self._blob_path(var_name)
            truncated = False
            if len(data) > MAX_VALUE_BYTES:
                data = data[:MAX_VALUE_BYTES]
                truncated = True
            tmp = blob.with_suffix(".blob.tmp")
            tmp.write_bytes(data)
            tmp.replace(blob)
            index = self._read_index()
            previous = index.get(var_name)
            # md is text, so preview keeps handle; binary preview is a tag
            label = ext.lstrip(".").upper()
            preview = f"[{label} {path.name} — {len(data)} bytes — use `loop context peek {var_name}` or host tool]"
            var = ContextVar(
                name=var_name,
                sha256=hashlib.sha256(data).hexdigest(),
                bytes=len(data),
                lines=1,
                preview=preview,
                source=source,
                kind=kind,
                truncated=truncated,
                created_at=previous.created_at if previous else _now(),
                updated_at=_now(),
                reads=previous.reads if previous else 0,
                tags=sorted(set(tags or [])),
            )
            index[var_name] = var
            self._write_index(index)
            self.prune(budget_bytes=self.budget_bytes, exclude=(var_name,))
            return var
        # text path: md, txt, csv, json, etc. — try utf-8, fallback to binary tag if decode fails
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            data = path.read_bytes()
            self._ensure()
            blob = self._blob_path(var_name)
            truncated = False
            if len(data) > MAX_VALUE_BYTES:
                data = data[:MAX_VALUE_BYTES]
                truncated = True
            tmp = blob.with_suffix(".blob.tmp")
            tmp.write_bytes(data)
            tmp.replace(blob)
            index = self._read_index()
            previous = index.get(var_name)
            preview = f"[binary {path.name} — {len(data)} bytes — use `loop context peek {var_name}`]"
            var = ContextVar(
                name=var_name,
                sha256=hashlib.sha256(data).hexdigest(),
                bytes=len(data),
                lines=1,
                preview=preview,
                source=source,
                kind="binary",
                truncated=truncated,
                created_at=previous.created_at if previous else _now(),
                updated_at=_now(),
                reads=previous.reads if previous else 0,
                tags=sorted(set(tags or [])),
            )
            index[var_name] = var
            self._write_index(index)
            self.prune(budget_bytes=self.budget_bytes, exclude=(var_name,))
            return var
        return self.put(var_name, text, source=source, kind="file", tags=tags)

    def delete(self, name: str) -> bool:
        index = self._read_index()
        if name not in index:
            return False
        index.pop(name)
        self._blob_path(name).unlink(missing_ok=True)
        self._write_index(index)
        return True

    def prune(
        self,
        *,
        budget_bytes: int = DEFAULT_LEDGER_BUDGET_BYTES,
        keep: int | None = None,
        max_age_days: float | None = None,
        exclude: tuple[str, ...] = (),
    ) -> list[str]:
        """Drop the coldest variables until the ledger fits its budget.

        Eviction order is oldest-updated first. Returns the names removed.
        """
        index = self._read_index()
        removed: list[str] = []
        ordered = [v for v in sorted(index.values(), key=lambda v: v.updated_at) if v.name not in exclude]

        if max_age_days is not None:
            cutoff = datetime.now(UTC).timestamp() - max_age_days * 86400
            for var in list(ordered):
                if _epoch(var.updated_at) < cutoff:
                    ordered.remove(var)
                    index.pop(var.name, None)
                    self._blob_path(var.name).unlink(missing_ok=True)
                    removed.append(var.name)

        if keep is not None:
            while len(ordered) > max(keep, 0):
                var = ordered.pop(0)
                index.pop(var.name, None)
                self._blob_path(var.name).unlink(missing_ok=True)
                removed.append(var.name)

        total = sum(v.bytes for v in ordered) + sum(
            index[n].bytes for n in exclude if n in index
        )
        while ordered and total > budget_bytes:
            var = ordered.pop(0)
            total -= var.bytes
            index.pop(var.name, None)
            self._blob_path(var.name).unlink(missing_ok=True)
            removed.append(var.name)

        if removed:
            self._write_index(index)
        return removed

    # -------------------------------------------------------------------- reads

    def get(self, name: str) -> ContextVar | None:
        return self._read_index().get(name)

    def list(self) -> list[ContextVar]:
        return sorted(self._read_index().values(), key=lambda v: v.updated_at, reverse=True)

    def total_bytes(self) -> int:
        return sum(v.bytes for v in self._read_index().values())

    def read(self, name: str, *, count_read: bool = True) -> str:
        """Return the full stored text. Prefer :meth:`peek` inside prompts."""
        blob = self._blob_path(name)
        if not blob.is_file():
            raise KeyError(name)
        if count_read:
            self._bump_reads(name)
        return blob.read_text(encoding="utf-8", errors="replace")

    def peek(
        self,
        name: str,
        *,
        head: int | None = None,
        tail: int | None = None,
        lines: tuple[int, int] | None = None,
        grep: str | None = None,
        context_lines: int = 0,
        max_bytes: int = MAX_PEEK_BYTES,
    ) -> str:
        """Return a bounded slice of a variable.

        This is the recursive half of *context as a variable*: the host never
        loads the artifact, it queries it — ``head``/``tail`` for shape,
        ``lines`` for a known region, ``grep`` for evidence.
        """
        text = self.read(name)
        all_lines = text.splitlines()

        if grep is not None:
            try:
                pattern = re.compile(grep)
            except re.error as exc:
                raise ValueError(f"invalid --grep pattern: {exc}") from exc
            hits: list[int] = [i for i, line in enumerate(all_lines) if pattern.search(line)]
            wanted: set[int] = set()
            for i in hits:
                for j in range(
                    max(0, i - context_lines), min(len(all_lines), i + context_lines + 1)
                ):
                    wanted.add(j)
            selected = [f"{i + 1}: {all_lines[i]}" for i in sorted(wanted)]
            if not selected:
                return f"[uloop:no match for {grep!r} in @ctx:{name} ({len(all_lines)} lines)]"
        elif lines is not None:
            start, end = lines
            start = max(1, start)
            end = min(len(all_lines), end)
            selected = [f"{i}: {all_lines[i - 1]}" for i in range(start, end + 1)]
        elif head is not None:
            selected = all_lines[: max(0, head)]
        elif tail is not None:
            selected = all_lines[-max(0, tail) :] if tail else []
        else:
            selected = all_lines[:200]

        out = "\n".join(selected)
        encoded = out.encode("utf-8", errors="replace")
        if len(encoded) > max_bytes:
            out = encoded[:max_bytes].decode("utf-8", errors="ignore") + TRUNCATION_MARKER
        return out

    def _bump_reads(self, name: str) -> None:
        index = self._read_index()
        var = index.get(name)
        if var is None:
            return
        var.reads += 1
        self._write_index(index)

    # ------------------------------------------------------------- prompt views

    def render_index(self, *, limit: int = 12) -> str:
        """Markdown block describing the ledger, for injection into a prompt."""
        vars_ = self.list()[:limit]
        if not vars_:
            return ""
        lines = [
            "The following artifacts are already stored. Reference them by handle;",
            "do not ask for them to be pasted. Pull only the slice you need with",
            "`loop context peek <name> [--head N|--tail N|--lines A:B|--grep RE]`.",
            "",
        ]
        for var in vars_:
            origin = f" from `{var.source}`" if var.source else ""
            kind_tag = f" [{var.kind}]" if var.kind not in {"file", "text"} else ""
            lines.append(
                f"- `{var.handle}` — {var.lines} lines / {_human_bytes(var.bytes)}{kind_tag}{origin}"
                + (" *(truncated)*" if var.truncated else "")
            )
            if var.preview:
                lines.append(f"  > {var.preview}")
        return "\n".join(lines)

    def expand_handles(self, text: str, *, per_handle_lines: int = 40) -> str:
        """Replace ``@ctx:name`` handles in ``text`` with a bounded excerpt.

        Unknown handles are left verbatim and flagged, so a typo surfaces as a
        visible marker rather than a silently empty prompt.
        """
        index = self._read_index()

        def _sub(match: re.Match[str]) -> str:
            name = match.group(1)
            if name not in index:
                return f"{match.group(0)} *(unknown context variable)*"
            excerpt = self.peek(name, head=per_handle_lines)
            return (
                f"{match.group(0)} (first {per_handle_lines} lines; "
                f"`loop context peek {name}` for more)\n```\n{excerpt}\n```"
            )

        return HANDLE_RE.sub(_sub, text)


def parse_handles(text: str) -> list[str]:
    """Return the distinct context-variable names referenced in ``text``."""
    seen: list[str] = []
    for match in HANDLE_RE.finditer(text or ""):
        name = match.group(1)
        if name not in seen:
            seen.append(name)
    return seen


# ------------------------------------------------------------------- utilities


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _epoch(stamp: str) -> float:
    try:
        return datetime.fromisoformat(stamp).timestamp()
    except (TypeError, ValueError):
        return 0.0


def _preview(text: str) -> str:
    flat = " ".join(text.split())
    if len(flat) <= PREVIEW_BYTES:
        return flat
    return flat[:PREVIEW_BYTES].rstrip() + "…"


def _slug(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("_.-")
    cleaned = cleaned or "artifact"
    if not cleaned[0].isalnum():
        cleaned = f"a{cleaned}"
    return cleaned[:64]


def _human_bytes(size: int) -> str:
    step = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if step < 1024 or unit == "GB":
            return f"{step:.0f}{unit}" if unit == "B" else f"{step:.1f}{unit}"
        step /= 1024
    return f"{size}B"
