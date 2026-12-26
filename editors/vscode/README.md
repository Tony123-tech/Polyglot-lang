# Polyglot for VS Code

A grammar and a snippet file. No build step, no `node_modules`, nothing to
compile — VS Code loads a declarative extension like this directly.

## Install from this folder

1. Open VS Code.
2. `File > Open Folder…` and pick `editors/vscode`.
3. Press `F5`. A second VS Code window opens with the extension loaded; `.poly`
   files there are highlighted and the snippets work.

To keep it: copy `editors/vscode` into `~/.vscode/extensions/polyglot-lang-0.1.0`
and restart. To package it later, `vsce package` works on this directory as it
stands, but packaging is not required and not part of the test suite.

## What is here

| Path | Contents |
| --- | --- |
| `package.json` | Manifest: the `polyglot` language id, `.poly` extension, grammar and snippet contributions |
| `language-configuration.json` | `//` line comments, bracket pairs, the identifier pattern |
| `syntaxes/polyglot.tmLanguage.json` | TextMate grammar: keywords, builtin types, attributes, macros, strings with `{}` placeholders, numbers, operators |
| `snippets/polyglot.json` | `main`, `fn`, `fnterminates`, `let`, `letmut`, `for`, `while`, `match`, `iflet`, `struct`, `enum`, `impl`, `println`, `test` |

## Language server

`extension.js` starts `polyglot lsp` over stdio when a `.poly` file opens. It
uses `vscode-languageclient`, so run `npm install` in this folder first if you
want the client. Without that step, the grammar and snippets still work, and
the client shows a warning instead of failing.

Settings: `polyglot.lsp.enabled` (default `true`) and `polyglot.lsp.command`
(default `polyglot`). Commands: `Polyglot: Restart Language Server` and
`Polyglot: Start Language Server`.

## Tree-sitter

The separate `editors/tree-sitter-polyglot` folder has a tree-sitter grammar
and highlight query for editors that use tree-sitter.
