#!/usr/bin/env python3
"""Guard: a module-level constant bound twice, to different literals, in one module.

WHY. #2230 reached `main` because two branches each added a module-level
``NOT_A_FINITE_NUMBER = ...`` to tools/test_check_m1a_selection.py, about 130
lines apart. git merged both hunks with no textual conflict; each branch's own
``tools`` check was green over a file holding only its binding; the union
failed 23 tests on every open PR (#2223, #1987, #2219, #1933, #2224), each
rediscovering it through a 51-minute ``tools`` run. The defect existed only in
the union and only at import, so no per-PR check that does not run the union
could see it. This reads the tree the way CI checks it out -- on a
``pull_request`` that is the merge commit, the one place the union exists --
and answers in about a second.

WHAT IT READS. Assignments that run at import: the module body and the bodies
of its control-flow blocks (``if``/``try``/``with``/``for``/``while``/
``match``). Function and class bodies are not module scope and are not read.
A binding is a plain (``X = ...``), annotated (``X: T = ...``) or augmented
(``X += ...``) assignment whose target names an UPPER_CASE name; a tuple
target's names are read too. The right-hand side is evaluated with
``ast.literal_eval``; a binding whose right-hand side is not a literal is
recorded but never compared. Everything is read through ``ast``: a
``NAME = ...`` line inside a string literal is not code, and a grep guard
fires on that text.

FAIL (exit 1, a result): one name, in one module, bound to two different
literals at two positions that can both execute in one import. Literals are
compared by ``repr``, so ``1`` and ``True`` -- equal under ``==`` -- are
different constants. Two positions cannot both execute when they are the
``body`` and the ``orelse`` of one ``if``, two ``except`` handlers, a handler
and the ``else`` of one ``try``, or two cases of one ``match``; those pairs
are never compared.

Reported, never failed: the same literal twice; a non-literal rebinding,
including ``TRACES += [...]`` accumulation, which extends a list and cannot
shadow; a rebinding across exclusive branches.

REFUSED (exit 2, nothing was measured) when the whole tree cannot be seen: no
Python file under the root (``0`` over nothing reads as clean), a root that is
not a directory, or a file that does not parse. The file count is printed on
the verdict line of every outcome for the same reason. The skip set
(``.venv``, ``.loom``, ``.git``, ``__pycache__``, ``node_modules``) applies to
path components BELOW the root, never to the root's own path: the census this
guard grew from was first run from a worktree under ``.loom/`` and read zero
files.

OUT OF SCOPE, by decision (issue #2241):

  * ``global X`` reassigned inside a function -- 13 sites on ``main``, each
    deliberate and order-dependent (for example ``INJECT`` in
    tools/probes/tom_pitch_drop_fischer.py). A different mechanism.
  * class and function bodies, and names that are not UPPER_CASE.

WHAT SATISFIES THIS CHECK WHILE VIOLATING ITS INTENT (docs/verification-rules.md
rule 8), each with what was decided:

  * ``X = "a"`` then ``X = f(y)`` -- any non-literal right-hand side. A merge
    can add both. The pair is LISTED as "not comparable" rather than failed,
    because this tool cannot tell a recomputation from a shadow; closing it
    needs dataflow it does not have. The listing is a committed control.
  * ``X, Y = "b", 1`` after ``X = "a"``. The unpack target is LISTED as a "not
    comparable" rebinding of ``X``, not failed: element-wise matching of a
    literal tuple against a possibly nested or starred target is not a merge
    shape, and git's union adds statements, it does not rewrite an existing
    target into a tuple. Not hypothetical -- ``main`` holds one such pair,
    ``NOT_REACHED`` in tools/refusal_candidate_trace.py, the same value both
    times -- so the listing is a committed control.
  * ``globals()["X"] = "b"``, ``setattr``, ``exec``, ``from m import *``, a
    ``for``/``with ... as``/``import ... as`` binding, or a module-scope
    walrus: invisible here. Not closed -- all dynamic, none a merge shape, and
    the one dynamic form that occurs in this tree is the ``global`` item above.
  * a rebinding that is legitimate: a conditional override written with two
    literals (``DEBUG = False`` then ``if c: DEBUG = True``), or a
    ``try``/``except`` fallback. Both FAIL, deliberately -- the constant's
    value then depends on control flow, which is the same smell -- and both
    are absent from ``main`` (measured over 804 files: 0 different-literal
    pairs). The spelling that passes is the non-literal one, ``DEBUG = bool(c)``.

Controls: tools/test_check_module_constants.py.
"""
from __future__ import annotations

import argparse
import ast
import sys
from dataclasses import dataclass
from pathlib import Path

import exit_contract
import refusal

REPO = Path(__file__).resolve().parents[1]
SKIP = frozenset({".venv", ".loom", ".git", "__pycache__", "node_modules"})
SCOPED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
ASSIGN = (ast.Assign, ast.AugAssign, ast.AnnAssign)
TRY = (ast.Try,) + ((ast.TryStar,) if hasattr(ast, "TryStar") else ())
NOT_A_LITERAL = (ValueError, TypeError, SyntaxError, MemoryError, RecursionError)

DIFFERENT = "different literal"
SAME = "same literal"
NOT_COMPARABLE = "not comparable"
EXCLUSIVE = "exclusive branches"


class Refused(refusal.Refused, Exception):
    """Nothing was checked. Carries the reason token and the files read so far."""

    def __init__(self, reason: str, detail: str, parsed: int = 0):
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail
        self.parsed = parsed


@dataclass(frozen=True)
class Binding:
    file: str
    name: str
    value: str | None
    line: int
    where: str
    path: tuple

    def place(self) -> str:
        return f"{self.file}: {self.name} at line {self.line} ({self.where})"


@dataclass
class Report:
    files: int
    pairs: dict[str, list]


Pair = tuple[Binding, Binding]


def _literal(node: ast.stmt) -> str | None:
    if isinstance(node, ast.AugAssign):
        return None
    try:
        return repr(ast.literal_eval(node.value))
    except NOT_A_LITERAL:
        return None


def _unpack_names(target: ast.expr) -> list[ast.Name]:
    if isinstance(target, ast.Name):
        return [target]
    if isinstance(target, ast.Starred):
        return _unpack_names(target.value)
    if isinstance(target, (ast.Tuple, ast.List)):
        return [n for elt in target.elts for n in _unpack_names(elt)]
    return []


def _targets(node) -> list[tuple[str, bool]]:
    if isinstance(node, ast.AugAssign):
        targets = [node.target]
    elif isinstance(node, ast.AnnAssign):
        targets = [node.target] if node.value is not None else []
    else:
        targets = node.targets
    return [(n.id, isinstance(t, ast.Name))
            for t in targets for n in _unpack_names(t) if n.id.isupper()]


def _regions(node) -> list[tuple[str, list]]:
    out = []
    for field, value in ast.iter_fields(node):
        if not isinstance(value, list) or not value:
            continue
        if isinstance(value[0], ast.stmt):
            out.append((field, value))
        elif isinstance(value[0], ast.ExceptHandler):
            out.extend((f"handler:{i}", h.body) for i, h in enumerate(value))
        elif isinstance(value[0], ast.match_case):
            out.extend((f"case:{i}", c.body) for i, c in enumerate(value))
    return out


def _exclusive(kind: type, a: str, b: str) -> bool:
    if kind is ast.If:
        return {a, b} == {"body", "orelse"}
    if kind in TRY:
        return a.startswith("handler:") and (b.startswith("handler:") or b == "orelse")
    return kind is ast.Match


def _sequential(a: Binding, b: Binding) -> bool:
    for (ca, ra), (cb, rb) in zip(a.path, b.path):
        if ca is not cb:
            return True
        if ra != rb:
            return not _exclusive(type(ca), ra, rb)
    return True


def _walk(stmts, path: tuple, where: str, file: str, out: list[Binding]) -> None:
    for node in stmts:
        if isinstance(node, SCOPED):
            continue
        if isinstance(node, ASSIGN):
            value = _literal(node)
            for name, comparable in _targets(node):
                out.append(Binding(file, name, value if comparable else None,
                                   node.lineno, where, path))
        for region, inner in _regions(node):
            _walk(inner, path + ((node, region),),
                  f"{where}>{type(node).__name__.lower()}>{region}", file, out)


def compare(bindings: list[Binding]) -> dict[str, list[Pair]]:
    by: dict[tuple[str, str], list[Binding]] = {}
    for b in bindings:
        by.setdefault((b.file, b.name), []).append(b)
    pairs: dict[str, list[Pair]] = {k: [] for k in (DIFFERENT, SAME, NOT_COMPARABLE, EXCLUSIVE)}
    for group in by.values():
        for i, a in enumerate(group):
            for b in group[i + 1:]:
                if not _sequential(a, b):
                    why = EXCLUSIVE
                elif a.value is None or b.value is None:
                    why = NOT_COMPARABLE
                elif a.value != b.value:
                    why = DIFFERENT
                else:
                    why = SAME
                pairs[why].append((a, b))
    return pairs


def scan_tree(root: Path) -> Report:
    if not root.is_dir():
        raise Refused("not-a-directory", f"--root {root} is not a directory")
    files = [p for p in sorted(root.rglob("*.py"))
             if not any(part in SKIP for part in p.relative_to(root).parts)]
    bindings: list[Binding] = []
    unparsable: list[str] = []
    parsed = 0
    for path in files:
        rel = path.relative_to(root).as_posix()
        try:
            tree = ast.parse(path.read_bytes(), filename=rel)
        except (OSError, SyntaxError, ValueError) as exc:
            unparsable.append(f"{rel}: {exc}")
            continue
        parsed += 1
        _walk(tree.body, (), "module", rel, bindings)
    if unparsable:
        raise Refused(
            "unparsable-file",
            f"cannot parse {len(unparsable)} of {len(files)} files, so their "
            f"constants cannot be seen: " + "; ".join(unparsable), parsed)
    if parsed == 0:
        raise Refused("no-python-file", f"no Python file under {root}")
    return Report(parsed, compare(bindings))


def _print_not_fired(pairs: dict[str, list[Pair]]) -> None:
    print(f"  not fired, reported: {SAME} {len(pairs[SAME])}, "
          f"{NOT_COMPARABLE} {len(pairs[NOT_COMPARABLE])}, "
          f"{EXCLUSIVE} {len(pairs[EXCLUSIVE])}")
    for why in (NOT_COMPARABLE, SAME, EXCLUSIVE):
        for a, b in pairs[why]:
            print(f"  {a.place()} then line {b.line} ({b.where}) -- {why}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", type=Path, default=REPO,
                    help="directory to read (default: the repository)")
    a = ap.parse_args(argv)
    try:
        report = scan_tree(a.root.resolve())
    except Refused as exc:
        print(f"REFUSED: files parsed: {exc.parsed}: {exc.reason}: {exc.detail}")
        return exit_contract.REFUSED
    defects = report.pairs[DIFFERENT]
    print(f"{'FAIL' if defects else 'OK'}: files parsed: {report.files}, "
          f"module constants rebound to a different literal: {len(defects)}")
    for first, second in defects:
        print(f"  {first.place()} then line {second.line} ({second.where})")
        print(f"    line {first.line}: {first.value}")
        print(f"    line {second.line}: {second.value}")
    if defects:
        print("  the #2230 shape: two branches each added this constant and git "
              "merged both hunks -- keep one binding, or rename the other")
    _print_not_fired(report.pairs)
    return exit_contract.FAIL if defects else exit_contract.PASS


if __name__ == "__main__":
    sys.exit(main())
