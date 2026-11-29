"""tools/refusal.py: the shared base class catches sibling subclasses by
class, and nothing else (#784); and its int_field guard raises the caller's
own Refused naming the row, never a bare ValueError (#2338)."""
from __future__ import annotations

import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import refusal                                                    # noqa: E402


def test_refused_is_a_single_exception_subclass():
    assert issubclass(refusal.Refused, Exception)


def test_a_sibling_subclass_is_caught_by_except_refusal_refused():
    class CorpusRefused(refusal.Refused):
        """the shape a module's own Refused takes once re-based (#815)"""

    caught = None
    try:
        raise CorpusRefused("the corpus is 24-bit; reference must be 16-bit")
    except refusal.Refused as exc:
        caught = exc
    assert isinstance(caught, CorpusRefused) and "16-bit" in str(caught)


def test_an_unrelated_exception_is_not_caught_by_except_refusal_refused():
    class Unrelated(RuntimeError):
        pass

    with pytest.raises(Unrelated):
        try:
            raise Unrelated("an implementation error, not a refusal")
        except refusal.Refused as exc:      # must not catch: the inverse defect
            raise AssertionError(f"refusal.Refused caught {type(exc).__name__}")


# ---- int_field: a tool-output row's integer field, or the caller's Refused ------
class Refused(refusal.Refused, ValueError):
    pass


@pytest.mark.parametrize("text", ["x", "1.0", "", "NONE", "-", "0x10", "6 cells"])
def test_a_field_int_rejects_is_refused_with_the_callers_own_class(text):
    with pytest.raises(Refused, match="not an integer") as info:
        refusal.int_field(text, "rpt END count", Refused)
    assert type(info.value) is Refused
    assert "rpt END count" in str(info.value) and repr(text) in str(info.value)
    assert isinstance(info.value.__cause__, ValueError)


@pytest.mark.parametrize("text,value", [("6", 6), (" 6 ", 6), ("-6", -6), ("1_000", 1000)])
def test_the_guard_accepts_whatever_int_accepts_its_stated_blind_spot(text, value):
    """`int_field` refuses exactly what int() refuses. A tool that wrote
    `1_000` or a padded ` 6 ` is read, not refused: the guard's domain is
    int()'s, stated here rather than left to be discovered."""
    assert refusal.int_field(text, "w", Refused) == value == int(text)


def test_the_base_class_is_refused_as_the_callers_class():
    """A raise of refusal.Refused escapes every module's `except Refused`
    (subclasses are siblings), which is the defect the helper exists to end."""
    with pytest.raises(TypeError, match="own Refused"):
        refusal.int_field("x", "w", refusal.Refused)
