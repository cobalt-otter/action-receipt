# Manifest v1

A manifest describes one synthetic operation in one run. Attempts sent on behalf of the same operation share the top-level key. Use another key for a different logical operation. Replay is serial and each run starts fresh.

```json
{
  "version": 1,
  "key": "sample-note-7",
  "policy": "keyed",
  "evidence": "complete",
  "expected": 1,
  "events": [
    {"at": 0, "type": "request", "attempt": "first"},
    {"at": 1, "type": "commit",  "attempt": "first"},
    {"at": 2, "type": "lost",    "attempt": "first"},
    {"at": 3, "type": "request", "attempt": "retry"},
    {"at": 4, "type": "commit",  "attempt": "retry"},
    {"at": 5, "type": "ack",     "attempt": "retry"}
  ]
}
```

## Fields

| Field | Accepted values |
|---|---|
| `version` | Integer 1 |
| `key`, `attempt` | 1–64 ASCII characters, beginning with a letter or digit. Later characters may also include dot, underscore and hyphen. |
| `policy` | `keyed` deduplicates writes by operation key. `append` records a separate effect per accepted commit attempt. |
| `evidence` | `complete` requests a final count from the settled ledger. `unavailable` withholds that read. |
| `expected` | Integer 0 or 1, fixed by the test author before replay |
| `events` | 1–256 typed events in list order |
| `at` | Integer tick, 0–1,000,000 inclusive, nondecreasing. Ties follow list order. Replay uses virtual time. |
| `type` | `request`, `commit`, `ack`, `lost`, `cancel` |

Use a UTF-8 JSON file of at most 65,536 bytes. An optional leading UTF-8 byte order mark (BOM) counts toward this limit. Input paths must name regular, non-symlink files; symbolic links are rejected on every platform, and on POSIX `O_NOFOLLOW` plus an open-descriptor `samestat` check also guard the open against races. Extra, missing and duplicate fields are input errors. All v1 fields above are required in their respective objects. Booleans are invalid in integer fields.

## Events and settlement

- `request` starts a fresh attempt identifier. Independent retries use different attempt identifiers under the same operation key.
- `commit` gives an uncanceled attempt one opportunity to call the ledger. The ledger decides whether it stores a new row. Cancellation before this tick suppresses the call.
- `cancel` suppresses a future commit for that attempt. Once the ledger has written the effect, cancellation leaves it recorded.
- `ack` and `lost` describe alternative client observations. Either may occur before or after a commit. A response observation does not settle a pending write.
- With complete evidence each requested attempt must reach a commit or cancellation before reconciliation. An unresolved request is an input error (exit 2). With unavailable evidence the runner returns UNKNOWN (exit 3) and hides internal commit events.

The JSON receipt contains `key`, `expected`, `timeline`, `recorded_effects`, `outcome` and `verdict`. With complete evidence, `recorded_effects` is a nonnegative integer. The outcome is `zero`, `one` or `multiple`. A matching count gives PASS, any mismatch gives FAIL. When the ledger cannot be inspected in the `unavailable` scenario, the count is null and both outcome and verdict indicate uncertainty. Malformed input produces an error before replay. These claims cover the one local run.

## Adapter

```python
from action_receipt.engine import load_manifest, run_manifest

class TinyLedger:
    def __init__(self, policy):
        self.rows = []
        self.policy = policy

    def commit(self, key, attempt):
        if self.policy == "append" or all(k != key for k, _ in self.rows):
            self.rows.append((key, attempt))

    def count(self, key):
        return sum(k == key for k, _ in self.rows)

receipt = run_manifest(
    load_manifest("action_receipt/scenarios/lost-retry.json"),
    ledger_factory=TinyLedger,
)
assert receipt["recorded_effects"] == 1
```

A trusted in-process factory creates a new synthetic ledger for each run. Implement `count(key)` by observing stored state. An adapter can expose duplicate writes from a single commit call. If a requested count cannot be observed, the adapter may raise `action_receipt.engine.EvidenceUnavailable` from `count`. The runner returns UNKNOWN with a redacted timeline. Errors raised by `commit`, and other read errors, propagate to the calling test. `unavailable` skips the count. The CLI accepts bounded data files and has no facility for loading adapter code from a manifest.

The separate Node.js example starts a short-lived local process for each write or count and uses a single private temporary file across that run. The harness serializes calls. This illustrates cross-language integration and does not exercise simultaneous writers or process-crash durability.

## Scope

Use synthetic effects only. The harness covers the event orders you supply. A passing run confirms one count in a local ledger. It provides no exactly-once guarantee for a real service.
