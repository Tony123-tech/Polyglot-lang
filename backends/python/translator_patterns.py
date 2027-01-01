"""Pattern-lowering helpers extracted from Translator.

This module holds low-risk helper methods used by match/pattern lowering.
Translator inherits PatternMixin to keep the public facade unchanged.
"""

from __future__ import annotations

import ast

from compiler.core.ast_nodes import (
    PatBinding,
    PatConst,
    PatEnum,
    PatIdent,
    PatLiteral,
    PatOr,
    PatPath,
    PatRange,
    PatRef,
    PatRest,
    PatSlice,
    PatStruct,
    PatTuple,
    PatWildcard,
    Pattern,
)


class PatternMixin:
    def _pattern_text(self, pattern: Pattern) -> str:
        if isinstance(pattern, PatIdent):
            return pattern.name
        if isinstance(pattern, PatWildcard):
            return "_"
        if isinstance(pattern, PatLiteral):
            value = pattern.value
            if hasattr(value, "raw"):
                return value.raw
            return str(getattr(value, "value", value))
        if isinstance(pattern, PatTuple):
            inner = ", ".join(self._pattern_text(item) for item in pattern.elems)
            if len(pattern.elems) == 1:
                inner += ","
            return f"({inner})"
        if isinstance(pattern, PatSlice):
            return "[" + ", ".join(self._pattern_text(item) for item in pattern.elems) + "]"
        if isinstance(pattern, PatStruct):
            parts = [self._pattern_text(f.pattern) for f in pattern.fields]
            if pattern.rest:
                parts.append("..")
            return pattern.path + " { " + ", ".join(parts) + " }"
        if isinstance(pattern, PatPath):
            return pattern.path
        if isinstance(pattern, PatConst):
            return pattern.path
        if isinstance(pattern, PatEnum):
            inner = ", ".join(self._pattern_text(item) for item in pattern.inner)
            return f"{pattern.path}({inner})"
        if isinstance(pattern, PatRef):
            return "&" + ("mut " if pattern.mutable else "") + self._pattern_text(pattern.inner)
        if isinstance(pattern, PatOr):
            return " | ".join(self._pattern_text(alt) for alt in pattern.alts)
        if isinstance(pattern, PatRange):
            start = self._pattern_text(pattern.start) if pattern.start is not None else ""
            end = self._pattern_text(pattern.end) if pattern.end is not None else ""
            op = "..=" if pattern.inclusive else ".."
            return f"{start}{op}{end}"
        if isinstance(pattern, PatBinding):
            mode = "mut " if pattern.mutable else ""
            return f"{mode}{pattern.name} @ {self._pattern_text(pattern.inner)}"
        if isinstance(pattern, PatRest):
            return ".."
        return type(pattern).__name__

    def _and_pattern_tests(self, tests: list[ast.expr]) -> ast.expr | None:
        if not tests:
            return None
        result = tests[0]
        for test in tests[1:]:
            result = ast.BoolOp(op=ast.And(), values=[result, test])
        return result

    def _split_path(self, path: str) -> list[str]:
        return [part for part in path.split("::") if part]

    def _path_to_expr(self, path: str) -> ast.expr:
        parts = self._split_path(path)
        if not parts:
            return ast.Name(id="None", ctx=ast.Load())
        expr: ast.expr = ast.Name(id=self._python_identifier(parts[0]), ctx=ast.Load())
        for part in parts[1:]:
            expr = ast.Attribute(value=expr, attr=self._python_identifier(part), ctx=ast.Load())
        return expr

    def _python_identifier(self, name: str) -> str:
        import keyword

        name = name.replace("-", "_")
        if keyword.iskeyword(name):
            name = name + "_"
        return name

    def _builtin_option_result_pattern(
        self,
        path: str,
        scrutinee_type: str | None,
    ) -> tuple[str, str] | None:
        """Return the built-in Option/Result variant described by ``path``.

        Bare ``Some``/``None``/``Ok``/``Err`` arms are treated as the built-in
        prelude variants unless the scrutinee is statically known to be a
        different enum. User enums can always use a qualified pattern such as
        ``Maybe::Some(x)``.
        """
        parts = path.split("::")
        variant = parts[-1]
        if len(parts) >= 2:
            qualifier = parts[-2]
            if qualifier == "Option" and variant in {"Some", "None"}:
                return "Option", variant
            if qualifier == "Result" and variant in {"Ok", "Err"}:
                return "Result", variant
            return None
        if variant in {"Some", "None"} and scrutinee_type in {None, "Option"}:
            return "Option", variant
        if variant in {"Ok", "Err"} and scrutinee_type in {None, "Result"}:
            return "Result", variant
        return None

    def _option_result_variant_test(
        self,
        container: str,
        variant: str,
        subject: ast.expr,
    ) -> ast.expr:
        method = {
            ("Option", "Some"): "is_some",
            ("Option", "None"): "is_none",
            ("Result", "Ok"): "is_ok",
            ("Result", "Err"): "is_err",
        }[(container, variant)]
        type_name = "_OptionTypes" if container == "Option" else f"_{container}"
        return ast.BoolOp(
            op=ast.And(),
            values=[
                ast.Call(
                    func=ast.Name(id="isinstance", ctx=ast.Load()),
                    args=[subject, ast.Name(id=type_name, ctx=ast.Load())],
                    keywords=[],
                ),
                ast.Call(
                    func=ast.Attribute(
                        value=subject,
                        attr=method,
                        ctx=ast.Load(),
                    ),
                    args=[],
                    keywords=[],
                ),
            ],
        )
