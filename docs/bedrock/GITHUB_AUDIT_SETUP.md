# Read-only AWS verification from GitHub

Prepared for account 989524731482; nothing in this change creates cloud resources or modifies IAM.

The audit-only implementation was merged through PR #183 after the dependency security fixes in PR #184, separate from the integration in draft PR #182. It does not change application code, production dependencies, migrations or AI gates. Its AWS SDK dependencies are isolated in requirements-bedrock-audit.lock. Offline tests live in checks/bedrock_audit_checks.py and run in a separate PR workflow without credentials or OIDC permissions.

The owner has confirmed the existing audit role ARN is exactly:

`arn:aws:iam::989524731482:role/CitizenCentricGitHubBedrockAuditReadOnly`

Diagnostic run [46308519961](https://github.com/PolitisUK/pcip/actions/runs/46308519961) verified GitHub's actual subject as `repo:PolitisUK@307562415/pcip@1307661072:environment:bedrock-audit`. Issuer `https://token.actions.githubusercontent.com`, audience `sts.amazonaws.com`, repository capitalisation and environment all matched. The owner confirmed on 30 November 2026 that the AWS audit role trust was updated to this exact immutable subject. The proposed trust template now reflects that verified claim, retaining exact StringEquals, both immutable IDs, the existing principal and audience. It does not change live AWS settings. The separate PR updating this template requires approval before merging. Protected audit run [46373495456](https://github.com/PolitisUK/pcip/actions/runs/46373495456) subsequently authenticated successfully as the audit role and verified account 989524731482. The completed run could not read the audit role's saved trust under its then-current IAM policy. The separate staging preparation proposal adds narrowly scoped self-inspection for a future approved run.

The historical name-only subject was incompatible with this repository's immutable format. Do not remove the IDs, lower-case the subject, use wildcards or change GitHub's subject configuration to work around it.

The manual workflow `.github/workflows/bedrock-aws-audit.yml` collects metadata only. It uses a dedicated 15-minute OIDC role, with a restrictive session policy, and never constructs a Bedrock Runtime client. It does not contact Azure, the application database or production. The JSON artifact is retained for seven days. API exceptions are categorised without their message text; logging output contains only presence/absence, not destinations or content. IAM policy documents are retained for review, so restrict repository/artifact access appropriately.

## One-time AWS and GitHub setup requiring separate approval

1. With working AWS administrative access, inspect existing identity providers and roles before making changes. If absent, the proposed GitHub OIDC provider URL is `https://token.actions.githubusercontent.com`, audience `sts.amazonaws.com`.
2. Use the existing audit role `CitizenCentricGitHubBedrockAuditReadOnly` at the exact ARN above; do not create or rename a role for this correction. Review `github-audit-trust.proposed.json` and `github-audit-permissions.proposed.json`. The trust is restricted to `repo:PolitisUK@307562415/pcip@1307661072:environment:bedrock-audit`. The permissions explicitly deny all operations outside the metadata allowlist, including model invocation, token counting and configuration mutations. This is the GitHub audit identity, separate from the proposed Azure staging runtime role `citizen-centric-bedrock-staging`. The audit reads that runtime role's metadata; it must not assume it or replace its name in the collector or IAM resource restrictions. No permanent keys or account-wide administrator policy are required.
3. Create/configure the GitHub environment `bedrock-audit` with required reviewers and restrict deployment branches to main only. No secrets are required. On 29 November 2026 the environment was created and the saved settings verified: main branch only (zero tags), required reviewer PolitisUK, prevent self-review disabled with explicit sole-administrator approval, administrator bypass disabled; no secrets or variables. PolitisUK may now manually approve its own run; required approval and administrator-bypass prevention remain in force. This GitHub setting does not change the OIDC subject or AWS permissions. The workflow also refuses refs other than main. Environment names in YAML do not themselves establish protection.
4. GitHub requires a workflow_dispatch workflow to exist on the default branch before its first manual run. PR #183 supplied the audit-only workflow on main. Draft PR #182 remains unmerged. PR #185 corrected credentials-action compatibility; PRs #186 and #187 introduced and retired the one-shot GitHub-only diagnostic. Do not rerun the live AWS audit without separate authorisation.
5. After the trust, role, environment protection and reviewed default-branch workflow are in place, run **Read-only Bedrock AWS audit** manually from Actions. Review `bedrock-aws-audit.json`. A failed read, absent role, unexpected destination, unavailable model or noncompliant retention/logging must remain a blocker. The report is evidence, never activation approval.

## Compatibility correction history

[Run 46302959273](https://github.com/PolitisUK/pcip/actions/runs/46302959273) was stopped after STS denied role assumption. The metadata collector was skipped and no report artifact was produced. The workflow had used a different audit role ARN from the actual ARN confirmed above. Correcting that target does not establish that STS will succeed; the next separately approved run must demonstrate it.

The same run reported that `allowed-account-ids` was not supported by the resolved `configure-aws-credentials` v4 action. The remediation pins that exact action revision, `7474bc4690e29a8392af63c5b98e7449536d5c3a`, removes the unsupported input, explicitly sets audience `sts.amazonaws.com`, and uses its supported `disable-retry: true` input to stop promptly on authentication failure. The collector retains its independent `sts:GetCallerIdentity` check for account `989524731482` before any IAM or Bedrock metadata reads. It fails closed on a wrong, missing or unverified account.

Offline tests check the exact audit ARN, separation from the Azure runtime role, supported inputs against a snapshot of the pinned upstream action manifest, manual-only/main-only workflow guards, environment name, OIDC trust claims and the unchanged metadata session-policy allowlist. `checks/fixtures/configure-aws-credentials-inputs.json` records the upstream URL and revision; review and refresh it against `action.yml` if the action revision changes. These checks do not verify live environment settings or a saved AWS policy.

This correction changes repository files only. It does not alter AWS roles, IAM policies, GitHub environment protections, Azure settings or production AI. Merge and any audit rerun remain subject to explicit approval.

## Scope and limits

The current audit inspects the proposed runtime role `citizen-centric-bedrock-staging` and the exact Politis Entra OIDC provider, including attached/inline policy documents and a permissions boundary. A differently named existing role is not discovered automatically; NoSuchEntity does not establish that no other federation exists. Truncated policy listings are unverified rather than silently accepted. It cannot establish effective access under SCPs, resource policies or an Azure token: staging must still prove issuer/audience/subject, signature acceptance and temporary-credential renewal under its actual managed identity.

The candidate is Sonnet 4.6, EU system profile `eu.anthropic.claude-sonnet-4-6`, source `eu-west-2`. Actual destination ARNs are read live; no listed destination is thereby approved. Only the seven UK/EU regions allowed by the integration can be inspected. Unexpected routing is recorded and blocked. Availability, account retention and logging are checked in the source and every accepted live destination. If routing cannot be read, only the source is inspected and the report fails incomplete. No terms are accepted and no model request is used to discover access.

The existing staging report confirms its system identity but has no live IAM/Bedrock evidence. This workflow is the proposed way to obtain that evidence without depending on this cloud browser's AWS Console access. It does not bypass the one-time need for authorised AWS access to establish GitHub trust. Do not enable advanced/paid AWS features to run it under the current authorisation.

References: https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-in-aws ; https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow ; https://docs.aws.amazon.com/bedrock/latest/APIReference/API_GetFoundationModelAvailability.html

## Immutable-subject template update

This repository-only update reflects the actual claims from diagnostic run 46308519961. The live audit remains manual-only and protected by bedrock-audit; credentials use the existing audit ARN, a 900-second session, metadata-only session policy and independent STS account verification. The separate proposed Azure runtime role remains citizen-centric-bedrock-staging and is unchanged. Tests reject the legacy format, changed IDs, wrong environment, wildcards and case differences. The retired diagnostic remains absent from active workflows.

## Live audit on 30 November 2026

One authorised execution of [run 46373495456](https://github.com/PolitisUK/pcip/actions/runs/46373495456), attempt 1, authenticated successfully and wrote the [metadata artifact](https://github.com/PolitisUK/pcip/actions/runs/46373495456/artifacts/15355267976). STS account identity was 989524731482. The workflow failed closed because metadata checks did not all meet requirements. No retry, infrastructure change, model invocation or research-data transmission occurred.

The London-source EU Sonnet 4.6 inference profile was ACTIVE and named all seven destinations: eu-west-2 (London), eu-west-1 (Ireland), eu-west-3 (Paris), eu-central-1 (Frankfurt), eu-north-1 (Stockholm), eu-south-1 (Milan), eu-south-2 (Spain). This is UK/EU routing, not UK-only, and observed destinations are not automatically approved.

| Region | Model metadata | Account retention | Invocation logging |
| --- | --- | --- | --- |
| eu-west-2 | Authorised, entitled and region available; agreement NOT_AVAILABLE | AccessDeniedException | AccessDeniedException |
| eu-west-1 | Authorised, entitled and region available; agreement NOT_AVAILABLE | AccessDeniedException | AccessDeniedException |
| eu-west-3 | Authorised, entitled and region available; agreement NOT_AVAILABLE | AccessDeniedException | AccessDeniedException |
| eu-central-1 | Authorised, entitled and region available; agreement NOT_AVAILABLE | AccessDeniedException | AccessDeniedException |
| eu-north-1 | Authorised, entitled and region available; agreement NOT_AVAILABLE | inherit, not explicit none | No logging configuration |
| eu-south-1 | ClientError, unverified | ClientError, unverified | ClientError, unverified |
| eu-south-2 | ClientError, unverified | ClientError, unverified | ClientError, unverified |

The exact proposed runtime role citizen-centric-bedrock-staging and Entra provider arn:aws:iam::989524731482:oidc-provider/sts.windows.net/dcfddcfb-bdb4-473d-b8bc-30527ff788fc/ each returned NoSuchEntityException. Different names/providers are not discovered by this audit. Runtime trust, permissions, boundary and actual Azure federation remain unverified.

Remaining remediation, requiring separate approval where it changes configuration:

1. Identify the actual intended Azure runtime role/provider, or prepare their creation from the actual managed-identity token issuer/audience/subject. Do not substitute the GitHub audit identity. No live Azure token exchange or renewal has been tested.
2. Review effective audit-role permissions, boundary and applicable SCPs for bedrock:GetAccountDataRetention and bedrock:GetModelInvocationLoggingConfiguration across all seven regions. The existing proposed metadata-only policy includes these reads; retain its invocation/write deny. The artifact does not establish which policy layer caused denial.
3. Resolve inherited retention and obtain explicit approved mode none in the source and every destination before the integration's zero-retention gate can pass. Inherit does not itself establish that data is retained; it leaves effective handling to broader/default settings. Do not reinterpret it as explicit none.
4. Review Anthropic access/use-case and agreement prerequisites. NOT_AVAILABLE is not complete model access. Review terms and approve any agreement separately; do not invoke the model to trigger automatic access or accept terms during an audit.
5. A separate diagnostic-code PR should preserve safe AWS error codes and HTTP status for generic ClientError results before any further approved run, to distinguish region/endpoint/account errors. Never log raw exception messages or tokens. No such collector change is included here.
6. Obtain routing approval for all seven destinations or design a separately reviewed UK-only option if required. Recheck all regional privacy/access controls after any separately approved fixes; no additional audit is authorised by this template PR.

Official interpretation references: [retention modes](https://docs.aws.amazon.com/bedrock/latest/userguide/data-retention.html), [model access and agreement availability](https://docs.aws.amazon.com/us_en/bedrock/latest/userguide/model-access.html). The report verifies no model quality, cost acceptance, supplier/legal approval or readiness for activation.

## Next preparatory phase

See [STAGING_PREPARATION.md](STAGING_PREPARATION.md) for the refreshed Azure identity, regional diagnostic limitations, proposed IAM JSON, retention/model-term review and approval-gated console sequence. PR #188 has been merged. The new collector and policy corrections are proposals on a separate review branch; they have not been applied to AWS or executed against the account. Region opt-in is diagnostic only: cross-region inference may route into non-enabled Regions.
