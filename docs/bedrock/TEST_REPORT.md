# Bedrock implementation test and acceptance report

29 November 2026. Local implementation evidence, not production acceptance.

## Completed checks

- Full backend regression run: **777 passed, 5 skipped**, **87% coverage**. The skipped checks require a real PostgreSQL service; their separate CI job is required before approval. Existing migration expectations were updated only where they refer to the new head (0038); the specific 0037 upgrade expectation remains 0037.
- Python 3.12 isolated environment. A real SQLite 3.51.3 CLI was built from official SQLite source for local migration rehearsals; no test was faked or skipped to hide a missing executable. This local tool is not shipped as an application dependency.
- Focused tests exercise the Bedrock adapter plus PR #181 redaction/budget/citation controls, factory default-off behaviour, exact policy/destination validation, ZDR/no-content-logging denial, token bounds, malformed output/stop reasons, bounded throttling retry, no auth/timeout retry, conservative financial charges, atomic two-scope reservation/duplicate settlement, wrong study/tenant, temporary identity refresh/claim refusal, current consent bundle, withdrawn/restricted source refusal and quotation fabrication. A real boto3 Stubber validates the Converse/CountTokens SDK request/response shape.
- HTTP tests cover owner/admin budget access, missing/invalid CSRF, initially unchecked opt-in, invalid limits/cross-study IDs and refusal of Bedrock where study governance is incomplete. Existing role/tenant/source/AI method gates retain their regression coverage.
- Disposable SQLite Alembic upgrade through **0038** and `alembic check` passed (no new upgrade operations detected). The historical expression-index reflection warning remains; PostgreSQL migration/drift is still required.
- Ruff enforced F/static correctness profile passed; Bandit medium-severity/medium-confidence passed; `pip check` passed; current `pip-audit -r requirements.lock`: **no known vulnerabilities found**. Existing runtime pins were retained where unaffected, while the vulnerable authentication/DNS/certificate/Otel stack and required compatible telemetry packages were updated; the AWS SDK is locked.
- `git diff --check` and targeted new/added-content secret-pattern checks passed. Existing dummy PostgreSQL fixture/CI credentials were distinguished from introduced secrets. New policy/IAM examples contain deliberately unapproved placeholders/expired dates, not credentials or live approval.
- Offline fictional evaluation plan ran: fifteen entries, three questions, zero inference calls.
- Metadata-only verification probe with empty configuration returned `blocked`, `AssistantUnavailable`, zero inference calls. This proves safe refusal for the local missing configuration, not live AWS privacy validation.

The exact final head/CI results are in the PR/checks. No passing result in this file should be interpreted as successful AWS authentication, live model evaluation or deployment.

## Required external acceptance still blocked

| Gate | Exact missing evidence | Smallest next action |
| --- | --- | --- |
| AWS account/identity | No account profile or managed-identity session in this environment | Owner signs into intended AWS account; use actual staging App Service identity for federation proof |
| Regional approval | European destinations not approved; UK-only Sonnet not listed | Owner reviews exact GetInferenceProfile destinations, purpose and contractual assessment |
| ZDR/no-review/no-training | Supplier docs read, actual account/settings/contracts unverified | Verify mode none/logging absent in all regions and retain accepted model/account terms |
| IAM and refresh | SDK/STS/claim tests use stubs | Actual staging audience/issuer/sub trust, denied identities and renewal rehearsal |
| PostgreSQL/concurrency | Local PostgreSQL service unavailable | Run the added budget atomicity test in CI's existing disposable PostgreSQL migration job |
| Real model quality | No paid calls authorised or made | Approve small fixed fictional evaluation spend and complete researcher rubric |
| Cloud logging | Local exception/SDK controls tested; hosted telemetry unknown | Inspect actual Application Insights/CloudTrail/Bedrock logging configuration/content capture |
| Governance | Legal amendments are drafts; no customer authorisation supplied | Controller/supplier/transfer/DPIA/consent and metadata retention approval |
| Production configuration | Existing fixed operation supports Azure only | Implement/review the narrowly fixed Bedrock operation after exact identifiers are known |
| Release | Production Azure image/revision/backup/readiness not verified | Read-only inventory and separately approved protected release/rollback record |

## Explicit non-results

No GPU or provisioned throughput; no AWS research storage; no permanent-key fallback; no synthetic answers passed off as model results; no real-data invocation; no production deployment, merge, setting/data change, invitation or legal publication. No claim of blanket GDPR, university, NHS or healthcare compliance. Source controls reduce risk; they do not establish semantic grounding, complete anonymisation or a production SLO.
