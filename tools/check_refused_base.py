#!/usr/bin/env python3
"""check_refused_base.py -- conformance guard for `class Refused`/`Refusal`.

Every module in this repository may define its own `Refused` (the name at the
raise and catch sites is deliberate and greppable), but from #784 on every
definition must RESOLVE to `refusal.Refused` -- directly
(`class Refused(refusal.Refused)`) or transitively through a chain of
sibling-chained definitions. Reusing a sibling's class by alias
(`Refused = other.Refused`) or re-import (`from other import Refused`) is the
correct pattern for a non-defining module and is never flagged: the guard
looks only at `class` definitions.

RESOLUTION IS TRANSITIVE, and deliberately source-based (no imports, no side
effects): a base like `bass.Refused` is followed through the module's own
`import a as b` / `from a import c as d` / `Refused = e.f` bindings into the
defining module, recursively, until it reaches `tools/refusal.py`'s
`Refused` (conforms) or a plain exception base such as `Exception` /
`RuntimeError` (does not). A syntactic check for a literal `refusal.Refused`
base would be unsatisfiable against the intended end state -- 5 definitions
are themselves sibling-chained -- which is why this walks the chain.

MODE: enforcing since #815 re-based the whole set: every definition must
resolve to `refusal.Refused`; any that does not is printed as a loud
`NON-CONFORMING:` line and the run exits 1. There is no baseline and no
allowlist. The one exemption is a bare `class Refusal:`/`Refused:` (no bases)
decorated `@dataclass`: it is a log record, not an exception -- it cannot be
raised, so it cannot be a refusal (the only one in the tree today is
fpga/midi_session.py's `Refusal`, #815). The exemption is keyed on no-bases +
dataclass decorator, NOT on the name, so naming an exception class `Refusal`
does not slip past it (rule 8), and every exempt key is printed for audit.

THE SECOND TERM IS KEYED ON THE BASE, NOT THE NAME (#2311). The term above
reads a definition only when it is CALLED `Refused`/`Refusal`, so a refusal
expressed as a `ValueError` subclass under any other name is invisible to it
and to every census that keys on the family: `qualified_domain.Rejected`
(`class Rejected(ValueError)`, whose own call site said "an unqualified preset
REFUSES") escaped four entry points as an exit-1 traceback before #2292, and
the census could not have listed it. `ValueError` is the base a developer
reaches for when an input is unusable, which is the refusal, so every class
that resolves to it, through repo classes too, must be CLASSIFIED: either on
`refusal.Refused` (a refusal, seen by every `except refusal.Refused`
boundary; `ValueError` stays as a secondary base so existing `except
ValueError` consumers keep working) or pinned in NON_REFUSAL_ALLOWLIST with a
reason. Anything else prints `UNCLASSIFIED:` and exits 1. The allow-list is
keyed on `<repo-relative path>:<ClassName>`, never on the name alone, and an
entry whose class no longer needs it (rebased, renamed, deleted) is itself
reported (`STALE ALLOW-LIST ENTRY:`): a dead exemption is a hole the next
class could fall into. The seven `class Refused(refusal.Refused, ValueError)`
siblings already in the tree conform through either term. The term reads
every `class` statement in the module, nested ones included, by its bases; a
nested class's repo-class bases resolve through module-level bindings only.

THE THIRD TERM IS KEYED ON THE CLASS'S OWN WORDS (#2337). The base-keyed term
nets `ValueError` only, so ten refusals on `Exception` / `RuntimeError` /
`AssertionError` -- `MidiPortRefused`, `UnwrapRefused`, `KitRefused`,
`ScanRefused`, `RigRefusal`, two `ControlRefused`, `InventoryRefused`,
`PreconditionRefused`, `ProseNeedsRefused` -- were on no census and past
every `except refusal.Refused` boundary. A net over every exception base
would list ~150 non-refusals (test stubs, plugin rigs, harness errors), so
this term needs a key, and a key can be renamed around; it therefore reads
THREE, and a class matching any of them, nested included, must be classified
one of three ways (on the base; pinned in NON_REFUSAL_ALLOWLIST; or, when it
IS a refusal whose re-base belongs to a tracked family, named in
DEFERRED_REBASE with the issue it waits on):

  * NAME -- the class is called `*Refused` / `*Refusal`, on any base, in or
    out of a def. No exception precondition: the family term flags a bare
    `class Refused:` too, and for the same reason.
  * DOCSTRING -- the class's own docstring says refuse / refuses / refused /
    refusal / REFUSED, in any case, as a whole word -- a `class
    Halt(RuntimeError)` whose docstring is `Refuses to continue.` is the
    input that defeats a name-only key, and this key catches it. Restricted
    to EXCEPTION classes (resolved through repo classes to a builtin
    exception): prose about refusal is everywhere in records and rigs, and a
    class that cannot be raised cannot be a refusal.
  * CENSUS -- the class name is in `refusal_exit_census.REFUSAL_CLASSES`,
    READ from that module, never copied: a name added there by hand is a
    refusal to the census and is not nothing to this guard.

Every row names the key(s) that listed it (`[listed by: ...]`), so a reader
who would rename around the term sees which key to rename around. The name
and docstring keys skip `test_*.py` (the census's own exclusion): harnesses
name refusal-shaped stubs on purpose (`HarnessRefused`, `_NotAKitRefusal`).
The base key is as #2311 shipped it and reads tests.

WHAT THIS TERM CANNOT SEE (rule 8, stated rather than hoped): a refusal whose
name says nothing AND whose docstring says nothing -- a `class
Halt(RuntimeError)` whose docstring is `The rig must not be used.` -- and a
class whose exception-ness is invisible because a base resolves to no
indexed module (a third-party exception). Only the runtime can see the
first; `tools/refusal_exit_shape_scan.py` and the exit census see the
second's effects. Neither is a reason to key on nothing.

Exit codes (this repository's convention; 2 = could not run, no evidence):
  0  clean -- every definition resolves to refusal.Refused, and every class
      the base, name, docstring or census key lists is on the base, pinned
      as a non-refusal, or deferred to a named issue
  1  at least one NON-CONFORMING definition (re-base it on refusal.Refused,
      preserving its secondary bases; do not catch Exception instead), or an
      UNCLASSIFIED class, or a stale / empty / issue-less list entry
  2  git could not run
  3  REFUSED -- a tracked (or given) `*.py` file failed to parse; a partial
     parse can never masquerade as a clean result
"""
from __future__ import annotations

import argparse
import ast
import builtins
import re
import subprocess
import sys
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import refusal_exit_census as census         # noqa: E402  (REFUSAL_CLASSES, read not copied)

CANONICAL_REL = "tools/refusal.py"
CANONICAL_CLASS = "Refused"
CLASS_NAMES = ("Refused", "Refusal")
# The builtin bases whose subclasses must be classified as refusal or not
# (#2311). A refusal kept its `ValueError` base through five classes because
# that is what "this input is unusable" is written as; the other exception
# bases carry ~150 non-refusal classes in this tree (test stubs, plugin
# rigs, harness errors), so a net over them would be a rubber stamp.
UNCLASSIFIED_BASES = ("ValueError",)
# The name key (#2337): a class CALLED a refusal, on any base.
REFUSAL_NAME = re.compile(r"(Refused|Refusal)$")
# The docstring key (#2337): the class's own words, as a whole word, in any
# case -- refuse / refuses / refused / refusal / REFUSED. `\b` keeps
# `prefused` out; `\w*` after `refus` reads every inflection.
REFUSAL_DOCSTRING = re.compile(r"\brefus\w*", re.IGNORECASE)
# A DEFERRED_REBASE reason must name the issue its re-base waits on with the
# phrase `tracked in #N`: that phrase, and no other `#N` the reason may cite,
# is the tracking issue the row prints.
DEFERRED_ISSUE = re.compile(r"\btracked in #(\d+)")
# Every builtin exception type, by name: what "is an exception class" resolves
# to, through repo classes, before the docstring key reads a class.
BUILTIN_EXCEPTIONS = frozenset(
    n for n in dir(builtins)
    if isinstance(getattr(builtins, n), type) and issubclass(getattr(builtins, n), BaseException))
# `<repo-relative path>:<ClassName>` -> why it is NOT a refusal. A class
# rebased onto refusal.Refused must be REMOVED from here: the entry goes
# stale and the run exits 1 until it does.
NON_REFUSAL_ALLOWLIST: dict[str, str] = {
    "tools/run_case.py:StaleBase":
        "a batch-level abort, not a per-case outcome: its own docstring says 'Not a per-case "
        "refusal', its two handlers (run_case.main, score_f1_rtl.main) exit 2 before any case "
        "runs, and on the base a per-case `except Refused` would swallow it as one case's "
        "refusal and keep running a batch whose premise is false. It stays in "
        "refusal_exit_census.REFUSAL_CLASSES for that exit code, which is why the census key "
        "lists it and this pin is what classifies it.",
}
# `<repo-relative path>:<ClassName>` -> why a refusal is NOT yet on the base.
# An entry must SAY it is a refusal and cite the open issue its re-base waits
# on; the guard prints every entry on every run, and an entry whose class no
# longer needs it (re-based, renamed, deleted) is reported like a stale pin.
DEFERRED_REBASE: dict[str, str] = {
    "model/audio_measure.py:NonFiniteAudio":
        "IS a refusal ('A refusal, not a failure'); a leaf of audio_measure.InsufficientEvidence, "
        "whose re-base is the defect class of #1751 / #1763 / #1782, with its own census "
        "(tools/estimator_refusal_census.py) and its own conversion in tools/run_case.py; the "
        "family is re-based at its root, never leaf by leaf -- tracked in #2347.",
    "model/reference_rigs.py:RenderRefusal":
        "IS a refusal (the host boundary will not vouch for the render); a leaf of "
        "audio_measure.InsufficientEvidence, re-based with its family at the root -- "
        "tracked in #2347.",
}


def git(*args: str, cwd: Path) -> str:
    r = subprocess.run(["git", *args], capture_output=True, text=True, cwd=cwd)
    if r.returncode != 0:
        print(f"git {' '.join(args)} failed: {r.stderr.strip()}", file=sys.stderr)
        raise SystemExit(2)
    return r.stdout


# ---- one shared index over the file set -------------------------------------
class Index:
    """Parsed modules, their `Refused`/`Refusal` class definitions, every
    other `class` definition (top level and nested, for the base-keyed term),
    and their module-level name bindings (imports, from-imports, aliases)."""

    def __init__(self, files: list[Path], root: Path):
        self.root = root
        self.files = files
        self.classes: dict[tuple[str, str], ast.ClassDef] = {}
        # every top-level class, whatever its name: what the base-keyed term
        # reads, and what a base like `Rejected` resolves THROUGH
        self.every_class: dict[tuple[str, str], ast.ClassDef] = {}
        self.nested: list[tuple[str, str, ast.ClassDef]] = []
        self.bindings: dict[str, dict[str, tuple]] = {}   # file -> name -> binding
        self.modules: dict[str, str] = {}                 # dotted or stem -> file
        self.stem_count: dict[str, int] = {}
        self.parse_errors: list[tuple[str, str]] = []
        self.canonical = str(root / CANONICAL_REL)
        every = sorted({str(f) for f in files} | {self.canonical})
        for f in every:
            stem = Path(f).stem
            self.stem_count[stem] = self.stem_count.get(stem, 0) + 1
        for f in every:
            self._index_file(Path(f))

    def _index_file(self, path: Path) -> None:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError as exc:
            self.parse_errors.append((str(path), f"{exc.msg} (line {exc.lineno})"))
            return
        try:
            rel = path.relative_to(self.root)
        except ValueError:
            rel = path                          # outside the tree: fixtures
        dotted = None if str(rel).startswith("..") \
            else ".".join(rel.with_suffix("").parts)
        bindings: dict[str, tuple] = {}
        for node in tree.body:              # top level only: a nested `class
            # Refused` is invisible here (none in the tree today; one would
            # have to be added to this walker, and the guard would not see it
            # until then -- the reason nested definitions stay out of style)
            if isinstance(node, ast.Import):
                for a in node.names:
                    bindings[a.asname or a.name.split(".")[0]] = \
                        ("import", a.name if a.asname else a.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                for a in node.names:
                    bindings[a.asname or a.name] = ("frommod", node.module, a.name)
            elif isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        bindings[t.id] = ("alias", node.value)
            elif isinstance(node, ast.ClassDef):
                self.every_class[(str(path), node.name)] = node
                if node.name in CLASS_NAMES:
                    self.classes[(str(path), node.name)] = node
        top = {id(n) for n in tree.body}
        for node in ast.walk(tree):    # the base-keyed term reads nested
            # classes too; the family term above stays top-level only
            if isinstance(node, ast.ClassDef) and id(node) not in top:
                self.nested.append((str(path), node.name, node))
        self.bindings[str(path)] = bindings
        if dotted:
            self.modules[dotted] = str(path)
        stem = path.stem
        if self.stem_count.get(stem) == 1:
            self.modules.setdefault(stem, str(path))

    # -- reference resolution -------------------------------------------------
    def _module_file(self, dotted: str) -> str | None:
        return self.modules.get(dotted)

    def _descend(self, current: tuple, attrs: list[str]) -> tuple | None:
        """Walk attribute segments from a ("module", dotted) or
        ("class", (file, name)) position."""
        for attr in attrs:
            if current[0] == "module":
                sub = self._module_file(f"{current[1]}.{attr}")
                if sub:
                    current = ("module", f"{current[1]}.{attr}")
                    continue
                path = self._module_file(current[1])
                if path is None:
                    return None
                current = self._local(path, attr)
            elif current[0] == "class":
                return None                     # attributes of a class: out of scope
            else:
                return None
            if current is None:
                return None
        return current

    def _local(self, path: str, name: str) -> tuple | None:
        """The value `name` binds to at module level in `path`."""
        if (path, name) in self.every_class:
            return ("class", (path, name))
        binding = self.bindings.get(path, {}).get(name)
        if binding is None:
            return None
        kind = binding[0]
        if kind == "import":
            return ("module", binding[1])
        if kind == "frommod":
            return self._descend(("module", binding[1]), [binding[2]])
        if kind == "alias":
            return self.resolve(path, binding[1])
        return None

    def resolve(self, path: str, node: ast.expr, _depth: int = 0) -> tuple | None:
        """A base expression -> ("class", (file, name)) | ("module", dotted) | None."""
        if _depth > 32:                          # alias cycle; refuse to hang
            return None
        if isinstance(node, ast.Name):
            return self._local(path, node.id)
        if isinstance(node, ast.Attribute):
            head, attrs = node, []
            while isinstance(head, ast.Attribute):
                attrs.insert(0, head.attr)
                head = head.value
            if not isinstance(head, ast.Name):
                return None
            base = self._local(path, head.id)
            if base is None:
                return None
            if base[0] == "module":
                dotted = ".".join([base[1], *attrs])
                if self._module_file(dotted):
                    return ("module", dotted)
                return self._descend(base, attrs)
            return self._descend(base, attrs) if not attrs else base
        return None


def base_repr(node: ast.expr) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.insert(0, node.attr)
        node = node.value
    parts.insert(0, node.id if isinstance(node, ast.Name) else "?")
    return ".".join(parts)


def key_for(path: str, name: str, node: ast.ClassDef, root: Path) -> str:
    """The baseline key: repo-relative POSIX, so the committed baseline is
    machine-independent (an absolute key can only ever match the checkout
    that wrote it). Same convention as Index._index_file's `rel`."""
    p = Path(path)
    try:
        p = p.relative_to(root)
    except ValueError:
        pass                               # a fixture outside the tree: as given
    bases = ";".join(sorted(base_repr(b) for b in node.bases))
    return f"{p.as_posix()}:{name}({bases})"


def _dataclass_record(node: ast.ClassDef) -> bool:
    """A bare `class Refusal:`/`class Refused:` (no bases) decorated
    `@dataclass` is a log record, not an exception: it cannot be raised (a
    non-Exception cannot be raised at all), so it cannot be a refusal. The
    exemption is keyed on no-bases + the dataclass decorator, NOT on the
    name -- naming an exception class `Refusal` buys nothing (rule 8) -- and
    a definition that gains any base stops being exempt and is checked
    normally."""
    if node.bases:
        return False
    for dec in node.decorator_list:
        target = dec.func if isinstance(dec, ast.Call) else dec
        if isinstance(target, ast.Name) and target.id == "dataclass":
            return True
        if isinstance(target, ast.Attribute) and target.attr == "dataclass":
            return True
    return False


def build_index(files: list[Path], root: Path) -> Index:
    """The shared index, or SystemExit(3): a file that does not parse
    makes every term's answer partial, so neither term reports."""
    ix = Index(files, root)
    if ix.parse_errors:
        for path, msg in ix.parse_errors:
            print(f"REFUSED: {path} does not parse: {msg}", file=sys.stderr)
        raise SystemExit(3)
    return ix


def nonconforming(files: list[Path], root: Path, ix: Index | None = None
                  ) -> tuple[list[tuple[str, int, str, str]], int, list[str]]:
    """([(key, lineno, name, bases-string)], total definitions examined,
    exempt keys) for every `class Refused`/`Refusal` that does not resolve,
    transitively, to `refusal.Refused`; exempt keys are the dataclass-record
    carve-outs (never raised, never caught -- see _dataclass_record). Raises
    SystemExit(3) on a parse failure rather than reporting a partial result."""
    ix = ix if ix is not None else build_index(files, root)
    out = []
    exempt = []
    for (path, name), node in sorted(ix.classes.items()):
        if path == ix.canonical and name == CANONICAL_CLASS:
            continue                             # the base itself is conforming
        if _dataclass_record(node):
            exempt.append(key_for(path, name, node, root))
            continue
        if _conforms(ix, path, name, frozenset()):
            continue
        bases = ", ".join(base_repr(b) for b in node.bases) or "(none)"
        out.append((key_for(path, name, node, root), node.lineno, name, bases))
    # the canonical anchor class is exempt by definition, never reportable
    total = len(ix.classes) - (1 if (ix.canonical, CANONICAL_CLASS) in ix.classes else 0)
    return out, total, exempt


def _conforms(ix: Index, path: str, name: str, seen: frozenset) -> bool:
    if (path, name) == (ix.canonical, CANONICAL_CLASS):
        return True
    if (path, name) in seen:
        return False                             # a cycle is not a chain to the base
    node = ix.every_class.get((path, name))
    if node is None:
        return False
    seen = seen | {(path, name)}
    for base in node.bases:
        r = ix.resolve(path, base)
        if r is None:
            continue
        if r[0] == "class":
            f, n = r[1]
            if (f, n) == (ix.canonical, CANONICAL_CLASS) or _conforms(ix, f, n, seen):
                return True
    return False


def class_key(path: str, name: str, root: Path) -> str:
    """`<repo-relative path>:<ClassName>` -- the allow-list key. It names the
    class and not its bases, so re-basing a class does not keep its exemption
    alive: the entry goes stale and is reported."""
    p = Path(path)
    try:
        p = p.relative_to(root)
    except ValueError:
        pass                               # a fixture outside the tree: as given
    return f"{p.as_posix()}:{name}"


def _reaches(ix: Index, path: str, node: ast.ClassDef, test, seen: frozenset) -> bool:
    """Whether `node`, as written in `path`, has a base `test(spelling,
    (file, name) | None)` accepts, directly or through the repo classes its
    bases resolve to. A base that resolves to no indexed class contributes
    its spelling alone."""
    if id(node) in seen:
        return False                         # a cycle is not a chain to the target
    seen = seen | {id(node)}
    for base in node.bases:
        r = ix.resolve(path, base)
        cls = r[1] if r is not None and r[0] == "class" else None
        if test(base_repr(base), cls):
            return True
        if cls is not None and cls in ix.every_class \
                and _reaches(ix, cls[0], ix.every_class[cls], test, seen):
            return True
    return False


def _is_test_file(path: str) -> bool:
    """`test_*.py` by basename -- refusal_exit_census.parse_sources' own
    exclusion, so the two instruments skip the same files."""
    return Path(path).name.startswith("test_")


def is_exception_class(ix: Index, path: str, node: ast.ClassDef) -> bool:
    """Whether `node`, as written in `path`, derives -- directly, or through
    repo classes its bases resolve to -- from a builtin exception. A base that
    resolves to no indexed class and is no builtin (a third-party exception)
    reads as NOT an exception: a stated blind spot of the docstring key, not
    a zero."""
    return _reaches(ix, path, node,
                    lambda s, c: c is None and s.split(".")[-1] in BUILTIN_EXCEPTIONS,
                    frozenset())


def listing_keys(ix: Index, path: str, node: ast.ClassDef, name: str) -> list[str]:
    """Which keys list this class (#2311's base key, then #2337's three):
    `base:<Builtin>`, `name`, `docstring`, `census`. Empty means no term of
    the guard reads the class."""
    keys = []
    for w in UNCLASSIFIED_BASES:
        if _reaches(ix, path, node, lambda s, c, w=w: s in (w, f"builtins.{w}"), frozenset()):
            keys.append(f"base:{w}")
    if _is_test_file(path):
        return keys                           # harnesses name refusal-shaped stubs on purpose
    if REFUSAL_NAME.search(name):
        keys.append("name")
    if name in census.REFUSAL_CLASSES:
        keys.append("census")
    doc = ast.get_docstring(node)
    if doc and REFUSAL_DOCSTRING.search(doc) and is_exception_class(ix, path, node):
        keys.append("docstring")
    return keys


def unclassified(ix: Index, full_tree: bool = False
                  ) -> tuple[list[tuple], list[str], list[tuple[str, str]]]:
    """The base-, name-, docstring- and census-keyed term (#2311, #2337):
    ([(key, lineno, name, bases-string, listing keys)], live list-classified
    keys, [(list key, problem)]) over every class in the index, whatever its
    name and nested ones included, that some key lists and that is not on
    `refusal.Refused`. A NON-CONFORMING `Refused`/`Refusal` is the first
    term's row and is not repeated here. The second list holds the live keys
    that NON_REFUSAL_ALLOWLIST or DEFERRED_REBASE classifies; the third, the
    entries in either list that classify nothing -- their class was rebased,
    renamed or deleted, the entry carries no reason, or a deferral cites no
    issue -- so a dead exemption cannot wait for the next class to claim it.

    A list entry is judged against the files this run INDEXED: on `full_tree`
    every entry is (a typo'd path is stale there); a `--paths` run on a
    fixture says nothing about an entry naming a file it was not asked
    about, and does not pretend to."""
    canonical = (ix.canonical, CANONICAL_CLASS)
    rows: list[tuple] = []
    live: list[str] = []
    candidates = [((p, n), node) for (p, n), node in ix.every_class.items()]
    candidates += [((p, n), node) for p, n, node in ix.nested]
    for (path, name), node in sorted(candidates, key=lambda c: (c[0][0], c[1].lineno)):
        if (path, name) == canonical or _dataclass_record(node):
            continue
        if _reaches(ix, path, node, lambda s, c: c == canonical, frozenset()):
            continue                         # on refusal.Refused: a classified refusal
        if (path, name) in ix.classes:
            continue                         # NON-CONFORMING: the first term's row
        keys = listing_keys(ix, path, node, name)
        if not keys:
            continue                         # no key reads this class
        key = class_key(path, name, ix.root)
        live.append(key)
        if key in NON_REFUSAL_ALLOWLIST or key in DEFERRED_REBASE:
            continue
        bases = ", ".join(base_repr(b) for b in node.bases) or "(none)"
        rows.append((key, node.lineno, name, bases, keys))
    # A list entry is judged against the files this run INDEXED (see the
    # docstring): `full_tree` judges every entry, so a committed typo'd path
    # is stale there and nowhere else.
    indexed = {_rel_posix(str(f), ix.root) for f in ix.files} | {_rel_posix(ix.canonical, ix.root)}
    judged = lambda k: full_tree or k.split(":", 1)[0] in indexed
    problems = [(k, "no reason given" if not v.strip() else "no unclassified class matches it")
                for k, v in sorted(NON_REFUSAL_ALLOWLIST.items())
                if judged(k) and (k not in live or not v.strip())]
    problems += [(k, "no reason given" if not v.strip()
                  else "cites no issue (#N); name the issue the re-base waits on"
                  if not DEFERRED_ISSUE.search(v) else "no unclassified class matches it")
                 for k, v in sorted(DEFERRED_REBASE.items())
                 if judged(k) and (k not in live or not v.strip() or not DEFERRED_ISSUE.search(v))]
    return rows, [k for k in live if k in NON_REFUSAL_ALLOWLIST or k in DEFERRED_REBASE], problems


def _rel_posix(path: str, root: Path) -> str:
    """A path as `class_key` spells its path part: repo-relative POSIX, or as
    given when the file is outside the tree (a fixture)."""
    p = Path(path)
    try:
        p = p.relative_to(root)
    except ValueError:
        pass
    return p.as_posix()


def repo_root() -> Path:
    """The repository this guard is part of (anchored here, not at the caller's
    cwd, so pytest and make resolve the same tree)."""
    here = Path(__file__).resolve().parent
    return Path(git("rev-parse", "--show-toplevel", cwd=here).strip())


def _collect(root: Path, paths: list[str] | None) -> list[Path]:
    if paths:
        return [Path(p) for p in paths]
    listed = git("ls-files", "*.py", cwd=root).splitlines()
    return [root / p for p in listed]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--paths", nargs="*", default=None,
                    help="check these files instead of every tracked *.py")
    a = ap.parse_args(argv)

    try:
        root = repo_root()
        ix = build_index(_collect(root, a.paths), root)
        found, total, exempt = nonconforming([], root, ix)
        unclass, allowed, stale = unclassified(ix, full_tree=a.paths is None)
    except SystemExit as exc:                    # git failure (2) or a parse refusal (3)
        return int(exc.code or 0)

    for k, line, name, bases in found:
        print(f"  NON-CONFORMING: {k} <- [{bases}]")
    for k in exempt:
        print(f"  exempt (dataclass record, not an exception): {k}")
    print(f"{len(found)} of {total} definition(s) do not resolve to refusal.Refused "
          f"({len(exempt)} exempt dataclass record(s))")
    for k, line, name, bases, keys in unclass:
        print(f"  UNCLASSIFIED: {k} <- [{bases}] (line {line}) [listed by: {', '.join(keys)}]: "
              f"neither on refusal.Refused nor in NON_REFUSAL_ALLOWLIST / DEFERRED_REBASE")
    bad = {k for k, _ in stale}
    pinned = [k for k in allowed if k in NON_REFUSAL_ALLOWLIST and k not in bad]
    deferred = [k for k in allowed if k in DEFERRED_REBASE and k not in bad]
    for k in pinned:
        print(f"  allow-listed (not a refusal): {k} -- {NON_REFUSAL_ALLOWLIST[k]}")
    for k in deferred:
        issue = DEFERRED_ISSUE.search(DEFERRED_REBASE[k])
        print(f"  deferred (a refusal; re-base tracked in #{issue.group(1) if issue else '?'}): "
              f"{k} -- {DEFERRED_REBASE[k]}")
    for k, why in stale:
        label = "STALE ALLOW-LIST ENTRY" if k in NON_REFUSAL_ALLOWLIST else "STALE DEFERRED ENTRY"
        tail = ("cite the issue" if why.startswith("cites no issue") else "remove it")
        print(f"  {label}: {k} -- {why}; {tail}")
    print(f"{len(unclass)} unclassified class(es) "
          f"({len(pinned)} allow-listed as non-refusals, {len(deferred)} deferred, "
          f"{len(stale)} stale list entries)")
    if unclass or stale:
        print(f"\nevery class a key lists -- a {'/'.join(UNCLASSIFIED_BASES)} base, a name ending "
              f"Refused/Refusal, a docstring that says refuse, or the census set -- is either a "
              f"refusal, re-based on refusal.Refused with its old base kept so `except <base>` "
              f"consumers keep working; or it is not, and NON_REFUSAL_ALLOWLIST says why; or it "
              f"is a refusal whose re-base waits on a named issue, and DEFERRED_REBASE names it. "
              f"A list entry whose class no longer needs it is removed, never left.")
    if found:
        print(f"\nevery class Refused/Refusal must subclass refusal.Refused "
              f"(directly or through a conforming chain), preserving every "
              f"secondary base; the fix is the re-base, never `except Exception` "
              f"(an unexpected exception is an EXECUTION ERROR, not a refusal).")
    return 1 if (found or unclass or stale) else 0


if __name__ == "__main__":
    sys.exit(main())
