# Release process

1. Update the version in `pyproject.toml` and the changelog in `CHANGELOG.md`.
2. Run `make check-fast`, the default test lane and the slow lane.
3. Run `python3 tools/i18n_coverage.py --check`.
4. Build the wheel and source archive.
5. Generate the SBOM and sign the artifacts. The workflow
   `.github/workflows/release-artifacts.yml` runs these steps on a tag.
6. Create the GitHub release and attach the wheel, sdist, SBOM and signatures.
7. Update the Homebrew formula with `tools/update_homebrew.py`.

The release gate in `.github/workflows/release-gate.yml` checks the source tree
before the tag is cut. A failed gate blocks the release.
