# ActionReceipt

AI 工作流在写入后丢失响应，重试可能造成第二次写入。ActionReceipt 在本机重放一组带逻辑操作键的合成事件，查询账本中这个键对应的记录条数，再与预期比较。每次运行都从空账本开始。

ActionReceipt replays one synthetic logical operation and its attempts. It reports a timeline, a reconciled effect count and a verdict. The local test harness uses a fake clock and a fresh ledger. There are no model calls, accounts or runtime packages to configure.

[中文离线入门](docs/quickstart.zh-CN.html) · [Manifest and adapter contract](docs/protocol.md) · [Changes](CHANGELOG.md)

## Run in a minute / 快速运行

Requires Python 3.9+. Extract the source archive, open a terminal in its root, and run the commands below. On macOS or Linux, use `python3` if needed. Windows users can use `py -3`.

```sh
python -m action_receipt list
python -m action_receipt demo lost-retry
python -m action_receipt run action_receipt/scenarios/lost-retry.json --json
python -m action_receipt run action_receipt/scenarios/lost-retry.json --out new-receipt.json
```

The `lost-retry` fixture submits two attempts under one key. The first response is lost. The complete ledger contains one effect, so the final line reads `PASS  outcome=one  recorded_effects=1  expected=1`.

For a single-file install, download `action-receipt.pyz` from the release, keep it anywhere, and run `python action-receipt.pyz demo lost-retry`. You can also build the same archive offline with `python tools/build_zipapp.py`. No pip or virtual environment is required.

## Reading the result / 解读回执

| Demo | What happened | Observed effects | Verdict / exit |
| --- | --- | ---: | --- |
| `duplicate` | Two client sends share one logical key | 1 | PASS / 0 |
| `lost-retry` | A write settles, its response is lost and the client retries | 1 | PASS / 0 |
| `cancel-before` | The user cancels before commit | 0 | PASS / 0 |
| `cancel-after` | The user cancels after commit | 1 | PASS / 0 |
| `ambiguous` | The final ledger observation is unavailable | unknown | UNKNOWN / 3 |
| `double-write` | A deliberately faulty append policy stores both attempts | 2 | FAIL / 1 |

Invalid input exits 2 and prints a reason to standard error. A known count that differs from `expected` exits 1. In JSON, unavailable evidence is `"recorded_effects":null`. `expected` is the assertion supplied by the fixture author. The count comes from the ledger.

`UNKNOWN` 需要保留为“无法判定”。完整证据下的零条写入才是 `zero`。这里的验证范围是当前合成账本、当前操作键和给定事件顺序。外部服务的重试、并发与持久化语义需要各自验证。

## Connect a local synthetic ledger / 接入测试账本

Python callers pass a fresh ledger factory to `run_manifest`. The ledger implements `commit(key, attempt)` and `count(key)`. The optional Node.js example uses the same manifests against a separate file-backed ledger in a temporary directory. Node.js 18+ on PATH is only required for this example.

```sh
python examples/node_adapter.py lost-retry
python examples/node_adapter.py double-write
```

The second command deliberately exits 1. Use it as a negative control when wiring a test runner. [Adapter contract](docs/protocol.md#adapter)

## Verify / 本地验证

```sh
python -m unittest discover -s tests -v
python tools/build_zipapp.py
python dist/action-receipt.pyz demo lost-retry
```

Local reference measurement on an arm64 Mac running macOS 27.2.1 and CPython 3.15.2: eleven fresh-process runs of the six-event `lost-retry --json` demo took a median of 44.4 ms (39.7–51.0 ms), including interpreter startup. All eleven produced identical receipt bytes.

The workflow runs the suite and archive smoke test on Windows, macOS and Linux. A published release includes the portable CLI, its checksum list and the standalone Chinese guide. The examples generate only synthetic identifiers and data.

MITNC-1.0. [License](LICENSE) · [Dependency notices](THIRD_PARTY.md)

本分支中本项目有权授权的原创材料使用 [MITNC-1.0](LICENSE)。已发布的旧版、第三方组件和单独标注许可的快照，均保留各自的原许可。
