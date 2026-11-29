# Read-only AWS verification from GitHub

Prepared for account 989524731482; nothing in this change creates cloud resources or modifies IAM.

The manual workflow `.github/workflows/bedrock-aws-audit.yml` collects metadata only. It uses a dedicated 15-minute OIDC role, with a restrictive session policy, and never constructs a Bedrock Runtime client. It does not contact Azure, the application database or production. The JSON artifact is retained for seven days. API exceptions are categorised without their message text; logging output contains only presence/absence, not destinations or content. IAM policy documents are retained for review, so restrict repository/artifact access appropriately.

## One-time AWS and GitHub setup requiring separate approval

1. With working AWS administrative access, inspect existing identity providers and roles before making changes. If absent, the proposed GitHub OIDC provider URL is `https://token.actions.githubusercontent.com`, audience `sts.amazonaws.com`.
2. Proposed role name: `citizen-centric-github-bedrock-audit`. Review `github-audit-trust.proposed.json` and `github-audit-permissions.proposed.json`. The trust is restricted to `repo:PolitisUK/pcip:environment:bedrock-audit`. The permissions explicitly deny all operations outside the metadata allowlist, including model invocation, token counting and configuration mutations. This is separate from the Azure application's role. No permanent keys or account-wide administrator policy are required.
3. Create/configure the GitHub environment `bedrock-audit` with required reviewers, prevent self-review if available, and restrict deployment branches to main only. No secrets are required. These settings have not been applied and their availability depends on the repository's GitHub plan. The workflow also refuses refs other than main. Environment names in YAML do not themselves establish protection.
4. GitHub requires a workflow_dispatch workflow to exist on the default branch before its first manual run. The implementation remains on draft PR #182; it has not been merged, so the live workflow cannot yet be dispatched. Review and separately approve a narrow audit-only PR for main if needed; do not merge the entire Bedrock implementation just to enable diagnostics.
5. After the trust, role, environment protection and reviewed default-branch workflow are in place, run **Read-only Bedrock AWS audit** manually from Actions. Review `bedrock-aws-audit.json`. A failed read, absent role, unexpected destination, unavailable model or noncompliant retention/logging must remain a blocker. The report is evidence, never activation approval.

## Scope and limits

The current audit inspects the proposed runtime role `citizen-centric-bedrock-staging` and the exact Politis Entra OIDC provider, including attached/inline policy documents and a permissions boundary. A differently named existing role is not discovered automatically; NoSuchEntity does not establish that no other federation exists. Truncated policy listings are unverified rather than silently accepted. It cannot establish effective access under SCPs, resource policies or an Azure token: staging must still prove issuer/audience/subject, signature acceptance and temporary-credential renewal under its actual managed identity.

The candidate is Sonnet 4.6, EU system profile `eu.anthropic.claude-sonnet-4-6`, source `eu-west-2`. Actual destination ARNs are read live; no listed destination is thereby approved. Only the seven UK/EU regions allowed by the integration can be inspected. Unexpected routing is recorded and blocked. Availability, account retention and logging are checked in the source and every accepted live destination. If routing cannot be read, only the source is inspected and the report fails incomplete. No terms are accepted and no model request is used to discover access.

The existing staging report confirms its system identity but has no live IAM/Bedrock evidence. This workflow is the proposed way to obtain that evidence without depending on this cloud browser's AWS Console access. It does not bypass the one-time need for authorised AWS access to establish GitHub trust. Do not enable advanced/paid AWS features to run it under the current authorisation.

References: https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-in-aws ; https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow ; https://docs.aws.amazon.com/bedrock/latest/APIReference/API_GetFoundationModelAvailability.html
