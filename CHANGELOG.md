# Changelog

## 1.1.0

- Hardened `load_manifest` file opening against symlink following and check-to-open replacement: `lstat` rejects symlinks and non-regular files, `O_NOFOLLOW`/`O_NONBLOCK` are used where supported, and `fstat` verifies the opened descriptor matches the inspected file (`samestat`).
- Added `--out NEW_FILE.json` to `demo` and `run` to save the exact compact JSON receipt to a new file (never overwriting an existing path). The file is written before any stdout receipt is printed; write failures return 2 and clean up partial files created by that attempt. Exit codes (0 PASS, 1 FAIL, 2 error, 3 UNKNOWN) and stdout behavior are unchanged.

## 1.0.0 · 2026-12-03

- Replay duplicate sends, retry after a lost response, cancellation on either side of a write, unavailable evidence, and an intentionally duplicated effect.
- Compare an explicit expected count with a reconciled, per-key synthetic ledger. Emit a chronological receipt as text or JSON.
- Support a local Python ledger factory and demonstrate a separate synthetic ledger adapter.
- Distribute a reproducible, standard-library Python archive and an offline Chinese quickstart.
