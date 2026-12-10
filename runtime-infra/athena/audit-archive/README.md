# PN-18836 — Archive rollout

The CORE storage stack owns one optional nested stack. The existing per-log-group subscriptions, Kinesis, OpenSearch and logs-export are not replaced. No environment is enabled by this change. The Athena pointer index is outside this release.

| Storage configuration parameter | Meaning |
|---|---|
| AuditArchiveEnabled | Default false. Provision the archive once. Not a pause or teardown switch. |
| AuditArchiveAccountPolicyEnabled | Default false. Start/pause new deliveries by adding/removing the account policy. Disabling does not drain in-flight records or replay missed data. |
| AuditArchiveRetentionProfile | Required when enabled. SHORT_TERM: 1/2/3 days; STANDARD: 2/5/10 calendar years, production only. Errors follow the longest tier. |
| AuditArchiveObjectLockMode | GOVERNANCE (default) or COMPLIANCE; both allowed for either permitted profile. No unlocked bucket. |

Keep all four switches explicit in pn-configuration after provisioning. Do not remove the settings to roll back: updates can reuse previous parameter values. Setting provisioning to false detaches the retained child; it does not stop that child's ingestion or charges and can prevent re-creation under the same names. Pause the account policy instead.

The standard infra deployment publishes the child under `TemplateBucketBaseUrl/fragments/`. Storage passes the existing CORE Terraform output `EnvironmentType` to the child. Do not set it in the audit configuration. A missing or unsupported environment is rejected when provisioning; it does not block a legacy deployment with the archive disabled.

### Release and evidence

1. With the archive absent, compare the storage change set with the deployed baseline: no existing resource replacements, deletions or property changes. No change to logs-export. Outside prod, verify STANDARD is rejected.
2. Deploy the reviewed infra revision with the standard CORE CD. Review overlay changes, name collisions, warning routes, effective deploy permissions, SNS/KMS permissions and the regional account-subscription quota before enabling ingestion.
3. First provision with the account policy off and SHORT_TERM. Use only approved synthetic events; the account policy is **not** scoped to synthetic log groups. Before subscribing real production traffic, agree retention and recovery of the bootstrap interval. When promoting to STANDARD, existing versions are not extended automatically. Reconcile/extend by version explicitly where required, before their original deadlines; a lifecycle change is not a lock extension. COMPLIANCE cannot be shortened on already protected versions.
4. With authorized traffic, compare original CloudWatch messages with the actual Parquet columns (including numeric/string level and diagnostic event/result), verify all three tag tiers, error delivery/alerting and lock deadlines on the actual object versions. Check both lookup queries. Parquet is a typed projection, not evidence that the source message survived byte for byte.
5. Monitor Firehose ingest/conversion, retained S3 storage/versions, KMS requests, state transitions and Athena bytes scanned. SHORT_TERM skips the transition to Glacier Instant Retrieval; don't extrapolate its cost to STANDARD. No AWS cost or latency has been measured by the offline tests.

For local checks run test_archive.py using Python with the cfn-lint decoder installed and jq available. Set AUDIT_BASELINE_TEMPLATE to an absolute path containing the original storage template to enable the full legacy regression test. The lookup.sql queries are operator examples, not deployment actions.
