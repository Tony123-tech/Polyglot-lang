"""Focused tests for narrowed exception handlers in api/lsp.py and api/cli.py."""

import api.lsp as lsp


def test_binding_of_malformed_returns_none():
    assert lsp._binding_of("", {"line": 0, "character": 0}) is None


def test_scoped_completion_malformed_returns_list():
    result = lsp._scoped_completion_items("", {"line": 0, "character": 0})
    assert isinstance(result, list)


def test_imported_definition_non_file_uri_returns_none():
    assert lsp._imported_definition("/no/such/file.poly", "", {}) is None
