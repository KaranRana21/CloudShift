# Architecture & engineering decisions

## Boundaries

```text
[Operator dashboard]
        |
  [Local HTTP API]
        |
[Transactional commands]----[Idempotency receipts]
        |
[SQLite fleet/state]------[Append-only hash-chain journal]
        |
[Source bytes] --SHA256--> [Staged copy] --SHA256--> [verified]
        |
 [active_target metadata switches; no DNS changes]

Separate cloud staging exercise:
  pinned source S3 version -> SQS -> Lambda verifier -> staged S3 version
                                  |     |
                                  |   DynamoDB conditional receipt
                                  +----> DLQ (persistent errors)
```

The AWS worker has no API path from the local simulator today. It implements the bounded stage-copy concern independently. A production successor could replace local stage execution with an outbox-funded queue publisher and reconcile DynamoDB stage receipts into a durable control-plane database. That integration is not included or tested here.

## State machine

PENDING / FAILED / ROLLED_BACK → VERIFIED or FAILED
VERIFIED → APPROVED → CUTOVER → ROLLED_BACK

Stage requires its direct predecessor to be VERIFIED, APPROVED or CUTOVER. Approval needs verified state. Cutover requires predecessor CUTOVER, distinct approver/operator and current stage digest equality. Rollback requires stored source digest equality; it blocks children with cutover or approval. Source bytes remain unchanged throughout. Demo graph consists of three rooted chains of arbitrary depth. Batching is sequential topological order by fixed fixture ID, not a general graph sorter. Production registration should validate all dependencies against DAG cycles before executing a general topological scheduler.

## Consistency model

SQLite WAL mode, BEGIN IMMEDIATE acquires write intent before state reads. Each command commits state changes, journal and receipt together or rolls back. Duplicate key with identical request returns the earlier response even after state changes; same key with changed action/user/job is rejected. Deliberate staged corruption returns failed state and no stage bytes; retry requires a new key. Tested 24 concurrent deliveries of one request. This prevents duplicate logical transitions in one DB, not every possible external side-effect. Real migrations need side-effect-specific idempotency, persisted workflow transitions and reconciliation.

Audit hash = SHA-256(previous hash concatenated with canonical JSON payload). Readback checks sequence, links and each digest. DB triggers reject UPDATE and DELETE. DB admins can still alter chain, remove triggers, truncate last events, or recompute hashes; periodic externally anchored digest or signed WORM object store needed for stronger evidence.

## Interview-ready tradeoffs

- **Why no automatic cutover?** Data passing integrity checks doesn't ensure business continuity. Separate approval makes intended blast radius explicit.
- **Why check checksum twice?** Verifying source before staging and staged data before cutover reduces corruption and TOCTOU risk; real source writes must freeze or snapshot by version/binlog position.
- **What if duplicate queue delivery?** Stable job identity, pinned source version, deterministic destination key, conditional receipt. Reprocessing can create redundant S3 versions but not duplicate logical receipts.
- **What if copy succeeds but receipt fails?** Retry from pinned version and conditionally record verified version. Real service needs orphan-version retention policy and cost tracking.
- **Why SQLite?** Portable demo with real ACID state and no paid services. Multi-region production needs durable store and distributed workflow leases; scale tests should exercise actual network and storage.
- **What if dependency rollback fails?** Halt rollout and surface explicit manual recovery; do not blindly change source pointer. Stronger system uses reverse-topological rollback + compensating transactions.
- **What checks beyond checksum?** Real deployments validate DNS/TTL, HTTP status, TLS, sample transactions, DB replication lag, email delivery, caching, monitoring and downstream integration. Out of this isolated simulator.
- **Threat model:** Local CSRF token protects demo writes from ordinary cross-origin browser calls; Host allowlist blocks arbitrary browser Host. No real authorization; local users can choose fake identities. Production needs authentication, RBAC, policy-enforced approver identity, audit export, secrets management, TLS, rate limiting, and reviewed operating boundaries.

## Success measures

Measure actual controlled tests: duplicate command transitions count, integrity mismatches rejected, dependency gate enforcement, successful rollback count, audit validity, and benchmark timing. Real SLA/availability/latency, customer adoption and downtime require observed deployments. No fabricated zero-downtime or customer impact claims.
