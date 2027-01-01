"""Tests for the Python translator facade imports."""

from backends.python import translator as facade


def test_facade_reexports_runtime_names():
    assert hasattr(facade, "Translator")
    assert hasattr(facade, "PythonBackend")
    assert hasattr(facade, "compile_rust")
    assert hasattr(facade, "TYPE_MAP")
    assert hasattr(facade, "_runtime_namespace")
    assert hasattr(facade, "_Json")
