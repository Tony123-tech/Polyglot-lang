"""Tests for the Python translator facade imports."""

from backends.python import translator as facade
from backends.python.translator_patterns import PatternMixin


def test_facade_reexports_runtime_names():
    assert hasattr(facade, "Translator")
    assert hasattr(facade, "PythonBackend")
    assert hasattr(facade, "compile_rust")
    assert hasattr(facade, "TYPE_MAP")
    assert hasattr(facade, "_runtime_namespace")
    assert hasattr(facade, "_Json")


def test_translator_inherits_pattern_mixin():
    assert issubclass(facade.Translator, PatternMixin)
    assert hasattr(facade.Translator, "_pattern_text")
    assert hasattr(facade.Translator, "_path_to_expr")
