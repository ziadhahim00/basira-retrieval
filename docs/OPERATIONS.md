# Installation and recovery

Follow [Quick start](../README.md) from a clean checkout. Use the repository root as working directory for all commands including those in the other guides. In PowerShell define the following convenience function after creating .venv.

```powershell
function Invoke-Basira { & .\.venv\Scripts\python.exe -I -B -X utf8 runtime/app/launch.py @args }
Invoke-Basira status
Invoke-Basira engines
```

## Installation boundary

- Windows CPU v1 targets 64-bit CPython 3.13 with venv, pip and SQLite FTS5. Full uses torch 2.16.0+cpu. Internet access is needed for pip unless wheels have been staged locally. Model inference uses a local snapshot. Allow several GB for dependencies, unpacking, a 708 MB database, temporary validation copies and retained releases. Use a short writable path without `#` for the checkout and TEMP/TMP. Avoid sleep during long runs.
- Clear inherited BASIRA_* and Hugging Face cache variables in a fresh shell. The installer verifies the archives against assets.json, refuses differing existing files and records the requested profile in .basira-profile. With no marker the default is Core. BASIRA_PROFILE overrides the marker at process startup. Restart active processes after an installation change.
- For Full from scratch, install the Windows lock and run `install.py full ../BASIRA_RELEASE_ASSETS` in place of the Core install. Build S0 once and verify as in Quick start. Do not run build again for a Core upgrade. Use `Invoke-Basira serve --preload hybrid` to warm a service or `START_BASIRA.cmd` to open the Windows UI.
- Linux is an unverified target for this release. Use CPython 3.13, venv and FTS5, then `python3.13 -m venv .venv` and `. .venv/bin/activate`. Replace `& $py` with `python` and `$app` with `runtime/app/launch.py`. Core has no pip step. For an experimental Full install use `python -m pip install -r requirements/linux.txt` and check dependency compatibility first. The historical lock includes NVIDIA packages and may require substantial disk space. Only Windows CPU v1 is validated here.

## Assets and repair (legacy §6)

Keep archives outside the checkout. S0 restores canonical/S0 and notices. The model pack restores hf_home with intfloat/multilingual-e5-small at `614241f622f53c4eeff9890bdc4f31cfecc418b3`. The index pack restores sprint5/semantic_indexes. Compare with [assets.json](../assets.json) from a trusted copy. On damage use a clean checkout and the same verified packs. Never substitute a newer model. No model training is part of installation.

If the approved index is unavailable, run `python -I install.py full ../BASIRA_RELEASE_ASSETS --rebuild-index` with S0 and model archives, build S0 if necessary, then `Invoke-Basira index build` and `Invoke-Basira index validate`. The flag skips archive restoration. Building is a separate CPU-intensive step. Prefer `index update` after ingestion. An incompatible index blocks dense retrieval. Check `engines`, the model fingerprint, active release and free memory. A Windows native loader failure may persist after the built-in retry. Restart from the pinned environment and inspect diagnostics.

## Maintenance

Keep runtime/app/data private. Back up journal, identities, release files and canonical inputs. Keep at least the current and previous release and their indexes. Stop writers before copying. For recovery, point `--data` at a new empty directory.

```powershell
Invoke-Basira --data ../recovered restore --canonical canonical/S0 --journal runtime/app/data/journal
Invoke-Basira --data ../recovered verify
Invoke-Basira --data ../recovered index validate
```

Add `--target RELEASE_ID` to restore a specific lineage. Rebuild a missing matching index before serving. Verify on a temporary writable database copy protects the live FTS5 database.

## Validation levels

Run `python -I -B -X utf8 tools/core_tests.py` in an unprovisioned checkout for the same small suite as CI. It checks wiring, schema, normalization, FTS5 and fingerprints. No network or packs are needed for the tests themselves.

On a fresh provisioned S0 run `python -I -B -X utf8 tools/check_s0.py` and `python -I -B -X utf8 tools/check_default.py lexical` in Core. For the Full suite add basira-verification.zip (E0 parity fixture) and use the Full interpreter.

```powershell
& $py -I install.py full ../BASIRA_RELEASE_ASSETS --verification
& $py -m pip check
& $py -I -B -X utf8 tools/full_tests.py
& $py -I -B -X utf8 tools/check_default.py hybrid
& $py -I -B -X utf8 tools/regression.py
```

The historical suite selects the Core default with Full resources to preserve its original assertions. The separate profile tests exercise actual omitted-engine requests. Optional browser QA needs Node, Chrome and `npm install --no-save --package-lock=false playwright-core`. Append `--browser tools/ui.cjs` to check_default.py. This writes PNGs one directory above the checkout. Use a disposable parent directory. Do not publish reader tokens, client configs, receipts or runtime data.
