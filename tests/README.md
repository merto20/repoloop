# Cross-package tests

Root `tests/` is reserved for integration checks that span workspace packages
(for example `shellslim` failure frames mapped through `repoloop`).

Package-specific tests live under `packages/<name>/tests/`.

The 3-repo coding-task eval lives in `eval/`. `tests/test_eval_harness.py` only
checks the manifest and recorded companion defaults. Run `uv run python eval/run_eval.py`
and `uv run python eval/companions.py` to score suite vs baseline on the pinned repos.
