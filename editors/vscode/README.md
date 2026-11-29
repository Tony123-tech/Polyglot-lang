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

## Not included

No language server wiring. `polyglot lsp` speaks LSP over stdio and serves
diagnostics, hover, definition, document symbols, semantic tokens, and code
actions; a client that launches it would be a `vscode-languageclient`
dependency, which this skeleton deliberately does not carry. The grammar and
snippets are the part that needs no dependency at all.
