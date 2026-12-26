# tree-sitter-polyglot

A tree-sitter grammar for Polyglot (`.poly`) for editors that use
tree-sitter highlighting and structural navigation.

## Build and test

```sh
npm install
npm run generate
npm run test
```

The grammar covers declarations, blocks, statements, calls and literals.
Semantic rules, type checks and diagnostics stay in `polyglot check` and
`polyglot lsp`.

This folder is separate from the main test suite. It needs Node.js and the
tree-sitter CLI only when you rebuild the parser.
