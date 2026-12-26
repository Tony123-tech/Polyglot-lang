# Python backend: known issues

- Host exceptions can still surface from code paths not wrapped by the
  diagnostic layer; report them as E003 candidates.
- Performance is intentionally not tuned; the reference lane is a tree walker.
