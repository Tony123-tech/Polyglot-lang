# FAQ

## Which backend should I use?

Use `python` while developing. Use `native` when you need a compiled extension.

## Why does `polyglot check` fail while `polyglot run` works?

They share the same front end; a failure in `check` is a real diagnostic. Run
`polyglot explain <code>` for a fix example.

## Does `polyglot upgrade` install anything?

No. It only checks the package index and prints the command to run.

## How do I ignore a diagnostic?

Add a `.polyglotignore` line with a glob and optional code, for example
`tests/legacy/*.poly E003`.

## How do I report a security issue?

Follow [SECURITY.md](../SECURITY.md).
