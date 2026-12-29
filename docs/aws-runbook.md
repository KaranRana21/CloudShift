# AWS stage-copy exercise

**Not deployed.** No AWS credentials inspected, no cloud resources created, no cloud costs incurred. Terraform binary/provider validation unavailable in this session; CI includes init/validate (no apply). Worker behavior tested with fake S3/DynamoDB clients. Terraform and live integration must be reviewed before applying.

## Intended deployment

Single region (default ap-south-1), private versioned S3 bucket with SSE-S3, SQS Standard queue + DLQ encrypted using SQS-managed encryption, on-demand DynamoDB receipt table with point-in-time recovery, Lambda with tightly scoped IAM, CloudWatch logs retention and DLQ-visible-message alarm. CloudWatch alarm isn't wired to a notification destination, so operator must view/attach approved alert routing.

IAM permits source and stage version GET plus staged prefix PUT; no source write, no bucket listing, no DNS, no permissions to delete snapshots. DynamoDB reads and conditional inserts scoped to table. Lambda uses capped concurrency 4 and 30s timeout; event mapping single message per invocation, 180s SQS visibility timeout, 4 receives before DLQ. Object cap 10 MiB bounds memory, processing time and expected charges. Treat invalid messages as retryable until DLQ in this exercise; production should classify terminal vs transient errors and emit explicit failure receipts.

Optional user-run validation (requires Terraform/provider downloads; no provisioning by these commands):
```sh
terraform -chdir=aws init -backend=false
terraform -chdir=aws validate
```
Do not apply until cost/permissions and sandbox account reviewed.

### Test message

After explicit sandbox approval, load synthetic byte fixture at `source/site-001/snapshot`, capture version ID and SHA-256 checksum from the upload source, submit to staging queue:

```json
{"job_id":"site-001","sha256":"<64 lowercase hex characters>","source_version":"<pinned S3 version ID>"}
```

Verify DynamoDB VERIFIED receipt and compare exactly recorded staged object version digest to source. Re-send same message; worker should detect receipt and verify staged version before acknowledging replay. Send invalid digest/reused job with different digest; no VERIFIED receipt should be written for mismatched source; inspect DLQ after max receives. The worker handles partial failure responses to SQS, does not modify the control plane or DNS.

### Troubleshooting and rollback

- Source mismatch / missing pinned version: stop and compare manifest; never guess a version.
- AccessDenied: confirm resource-specific IAM and key prefixes, no broadening to `*`.
- DLQ growing: inspect classification and logs, fix source/policy then explicitly redrive selected messages with stable job ID. Don't purge blindly.
- Receipt exists but S3 version unreadable: fail replay, investigate deleted or missing version, manually restore exact artifact if authorized.
- AWS adapter only stages data, so rollback does not affect routing. Preserve receipts; delete staged test versions only after authorized teardown.
- Deletion precautions: versioned bucket contains versions and delete markers; force_destroy false to guard against accidental data deletion. Empty only approved sandbox fixtures before intentional destroy, verify remaining cost/resource status. State files contain resource identifiers, don't publish them.

## Cost drivers

No live cost quote. Charges depend on region, free-tier status, request counts, retention, data volume, log volume and backup/egress. Model: S3 versioned bytes GB-month + PUT/GET/version requests; SQS requests (send, receive, delete + retries); Lambda invocation and GB-seconds; DynamoDB read/write request units, bytes, PITR; CloudWatch ingest/retention and alarm. For 100 synthetic objects of 64 KiB, two logical copies total about 12.5 MiB before retries and extra versions. Actual cloud spend unmeasured; ask account owner to set budgets before sandbox apply. Never publicly expose AWS services or hard-code credentials.
