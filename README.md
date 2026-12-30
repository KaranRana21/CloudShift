# CloudShift — migration control plane

**A repeatable cloud migration exercise, not another hosting dashboard.** Built around real operational concerns: how to safely sequence dependent workloads, verify data integrity, prevent duplicate requests, preserve an audit trail, and reverse a cutover.

All included workload data is synthetic. Local demo makes no cloud calls, does not touch DNS or real hosting and incurs no cloud charges. AWS stage worker and deployment configuration are included separately; they have not been provisioned.

## Run

Requires Python 3.12+ (standard library only). No account or API key.

```sh
python -m cloudshift.server
```

Open http://127.0.0.1:8765. Default scenario: 18 synthetic sites with dependency chains and one injected transient corruption. Data persists in `cloudshift.db`. For another run: `python -m cloudshift.server --db demo2.db --count 100`.

1. Click **Stage eligible jobs**. Site 002 deliberately fails SHA-256 verification; its dependents remain pending.
2. Click again: checksum-verifying retry succeeds, blocked jobs can stage.
3. Select `release-manager`, approve a verified root job. Switch to `ops-lead`, cut over. Same actor cannot approve and cut over.
4. Roll back: traffic target changes from staged to source, in simulated metadata only. Child cutovers must roll back before their parents.
5. Journal shows state transitions, actors, digests and a verifiable hash chain. Refresh the browser to demonstrate persistent state.

## What works locally

- SQLite-backed state machine and transactional idempotency receipts.
- Synthetic bytes copied into stage, verified against original SHA-256 manifest; failed bytes rejected and attempt persisted.
- Dependency-aware staging; approval and cutover gates; separate simulated actor identities; dependent-first rollback.
- One request + state mutation + audit + receipt committed atomically. Concurrent duplicates return the same prior result.
- Append-only journal guarded by triggers, with hash-link verification. This is **application-level tamper evidence**, not an immutable store against a DB administrator.
- Local dashboard, bounded JSON API, session token, no network listener beyond loopback. **Demo actors are not authenticated identities.** Never expose this demo server to public networks.
- 12 unit/integration tests, actual local HTTP contract test, repeatable synthetic benchmark.
- Standalone AWS Lambda adapter with SQS partial batch responses, version-pinned S3 read/verified staged write, conditional DynamoDB receipt, SQS DLQ and Terraform resources. AWS adapter tested with fake clients, cloud integration untested.

## Verify

```sh
python -m unittest discover -s tests -v
python benchmark.py --count 100 --size 65536
node --check cloudshift/static/app.js
# Optional actual browser checks:
python -m pip install playwright
python -m playwright install chromium
python tests/browser_smoke.py
```

Actual execution evidence: [benchmark](docs/benchmark-result.json), [original local verification](docs/verification.md). [Hosted CI at 9fd5199](https://github.com/KaranRana21/CloudShift/actions/runs/52564794397) passed unit/integration tests, the Chromium acceptance workflow, and Terraform init/validate. No AWS resources were provisioned; no claim of measured production or cloud throughput.

## API

`GET /api/snapshot` returns jobs, counts and 30 audit events, chain status. The engine verifies the entire audit chain, not just events shown. `GET /api/session` returns session token for the developer-only loopback demo. `POST /api/commands` requires headers `X-CloudShift-Token` and `Idempotency-Key` and body:

```json
{"action":"approve","actor":"release-manager","job":"site-001"}
```

Actions: `stage`, `stage_batch` (no job), `approve`, `cutover`, `rollback`. Invalid transitions or reused keys with different request bodies return HTTP 409. A failed stage verification is an auditable job status, not an HTTP transport exception; use a new idempotency key for retry.

## Architecture

- [Architecture, state machine, failure semantics & interview tradeoffs](docs/architecture.md)
- [AWS stage-worker deployment design, cost model and runbook](docs/aws-runbook.md)

## Project positioning

A portfolio systems-engineering proof inspired by migration work, not a claim that this software was used by an employer or moved customer sites. Use measured local results only. AWS staging is supplied as implementation + IaC, not a live deployed system. Authentication, real snapshots, production durability, cutover approvals and Route53 integration require dedicated engineering and review before production use.
