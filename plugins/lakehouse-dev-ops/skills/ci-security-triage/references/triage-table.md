# CI triage table

Find the failing step, reproduce it, then apply the right fix. "Wrong fix" turns the check
green and leaves the problem.

## lint-and-uv

| Symptom | Likely cause | Right fix | Wrong fix |
| :--- | :--- | :--- | :--- |
| `uv lock --check`: lockfile needs to be updated | `pyproject.toml` changed without `uv.lock` | `uv lock`, read the diff, commit both files | Deleting `uv.lock` or the step |
| `ruff check`: `F401`, `I001`, `W293`, `E501` | Unused import, import order, blank line with spaces, long line | `uv run ruff check --fix .`, then read the diff | `# noqa` everywhere, adding the rule to `ignore` |
| `ruff format --check`: would be reformatted | File not formatted | `uv run ruff format .` | Excluding the file |
| `bash -n`: syntax error near `\r` | Windows line endings in the shell script | Save the script with LF endings | Removing the step |
| `docker compose config` fails | Indentation or a missing variable in `docker-compose.yml` | Fix the YAML. Keep `--quiet`: without it the command prints values from `.env` | Committing a `.env` |

## unit-tests

Run one test while you work on it:

```bash
docker compose run --rm spark-master pytest -q tests/<file>.py -k <name> -x
```

| Symptom | Likely cause | Right fix |
| :--- | :--- | :--- |
| `ModuleNotFoundError: pandas` in the container, green on GitHub | The Spark image has fewer packages than CI | Not a CI failure. Run that file with `uv run pytest` |
| `JAVA_GATEWAY_EXITED` with `UnknownHostException` | Container without a resolvable host name | Add `--hostname localhost` when running offline |
| `JAVA_GATEWAY_EXITED`, or "Unable to locate a Java Runtime" | No Java on this computer | Run the tests in Docker |
| `SparkOutOfMemoryError` or `OutOfMemoryError: Java heap space` | The whole suite shares one JVM | Release cached DataFrames; see `tests/conftest.py`. Do not delete tests |
| `Failed to find data source: delta` | Image built without the Delta JARs | `docker compose build` |
| `fixture 'spark' not found` | Test file outside `tests/`, so `conftest.py` is not loaded | Move it under `tests/` |
| Green alone, red in the full run | Tests share state (same table path, cached data) | Write under `tmp_path`, do not depend on test order |
| Green here, red on GitHub | Depends on an untracked file, on `data/`, or on your branch being behind | Run with `--merge origin/main`; build test data inside the test |

A red test is wrong or the code is wrong. Find out which before editing either one.

## gitleaks (scans the whole Git history)

| Symptom | Right fix | Wrong fix |
| :--- | :--- | :--- |
| A real secret | 1. Revoke or rotate it. 2. Remove it from the code. 3. Agree with the team whether to rewrite history | A new commit that only deletes the line |
| A fake value in a test | Make it look obviously fake, or add a narrow entry to `.gitleaks.toml` that a teammate reviews | Allowlisting a whole folder |

A later commit does not make this job green, because the old commit is still scanned.

## semgrep

| Symptom | Right fix | Wrong fix |
| :--- | :--- | :--- |
| `subprocess-shell-true` and similar | Pass the command as a list, without `shell=True` | Removing the rule set from `ci.yml` |
| `last-user-is-root` in a Dockerfile | Switch to a non-root `USER` at the end | Adding the Dockerfile to `.semgrepignore` |
| A false positive | `# nosemgrep: <rule-id>` on that line, with the reason | A bare `# nosemgrep` |

## trivy

| Symptom | Right fix | Wrong fix |
| :--- | :--- | :--- |
| `CVE-...` with a fixed version | `uv lock --upgrade-package <name>`, then run the tests | Dropping `CRITICAL,HIGH` or setting `exit-code: 0` |
| A CVE that cannot be upgraded yet | `.trivyignore` with the id, the reason and a date to revisit | Ignoring it without a note |
| `DS-0002` image user should not be root | Non-root `USER` in the Dockerfile | Skipping the config scan |

## Repository safety

| Symptom | Right fix |
| :--- | :--- |
| `.env`, `data/`, `lakehouse/` or `logs/` not ignored | Add them to `.gitignore` |
| `.env` or data files in Git history | Treat the values as leaked and rotate them. `.gitignore` does not remove history |
