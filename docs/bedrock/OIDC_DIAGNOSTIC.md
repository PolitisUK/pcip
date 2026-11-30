# Completed GitHub-only OIDC diagnostic

This protected diagnostic obtains one OIDC token from GitHub with audience `sts.amazonaws.com`, decodes selected claims locally in runner memory and compares them exactly with `github-audit-trust.proposed.json`, which the owner manually confirmed as the intended saved trust policy. It does not read AWS's current policy and makes no AWS request, role assumption, model call or cloud change.

Only issuer, audience, subject, repository/owner names and IDs, environment, ref, event, workflow references and run identifiers may appear in its JSON log report. The raw token, request bearer, full response, full payload, JWT ID and exception messages are never printed or written. No artifact or cache is uploaded. Core dumps are disabled. Python cannot guarantee secure erasure of strings in memory; memory exists only for the ephemeral process and runner.

`bedrock-oidc-diagnostic.yml` is manual-only, main-only and uses the existing `bedrock-audit` environment. It grants only contents read and id-token write. Required manual approval, main-only branch restrictions, zero tags and disabled administrator bypass must remain intact. Self-review remains allowed under the owner's earlier sole-administrator authorisation. No settings are changed by this PR.

The first workflow run and first attempt only may execute its job (`run_number == 1`, `run_attempt == 1`). Subsequent dispatches/reruns are skipped. Do not retry an unsuccessful token request: the owner authorised one diagnostic execution. After the successful single execution, the cleanup change removes the active workflow. Its reviewed YAML is retained only as a test fixture under checks/fixtures, where GitHub does not discover executable workflows.

The code uses the GitHub-provided OIDC endpoint, restricts it to HTTPS under `.actions.githubusercontent.com`, refuses redirects and makes one request with a 20-second timeout. It never constructs an AWS client or reads application settings/data. `sts.amazonaws.com` is an audience string, not a network destination.

## Interpretation

A successful job means the diagnostic collected claims. Inspect `status` and each `exact_match`; a mismatch is reported without failing collection. Capitalisation is not normalised for trust evaluation. `case_only_difference` is diagnostic information, never acceptance.

GitHub documents immutable subject formats containing owner and repository IDs for newer or opted-in repositories. The diagnostic recognises the environment-specific immutable format; the historical run compared it with the then-recorded legacy subject. The current proposed template now uses the verified immutable subject. Other custom subject formats are retained verbatim in the allowlisted subject claim, subject to length/control-character/token-shape checks.

The diagnostic is a separate workflow. If custom subject templates include a workflow reference, its subject may differ from `bedrock-aws-audit.yml`; do not copy a diagnostic-specific subject into the audit role trust. Determine the corresponding exact audit-workflow subject before proposing any correction. With the ordinary environment-based legacy or immutable subject, both jobs share repository and environment context.

This tool decodes a token obtained from the HTTPS GitHub endpoint; it does not independently verify its JWT signature or prove AWS accepts it. A matching comparison does not prove the live saved IAM policy is identical, the provider is configured correctly or other policy layers permit assumption. Actual Azure staging managed-identity authentication remains a separate verification.

References:
- https://docs.github.com/en/actions/reference/security/oidc
- https://github.com/github/docs/blob/main/content/actions/reference/security/oidc.md

No trust policy, identity provider, GitHub subject template or runtime role is changed here. Present any exact proposed correction separately; do not weaken conditions or use wildcards.

## Completed execution and retirement

PR #186 introduced the diagnostic after all CI passed (697 backend, four PostgreSQL, 39 focused checks, security and Docker). One protected run completed successfully: https://github.com/PolitisUK/pcip/actions/runs/46308519961 . There was one GitHub token request and no AWS request. No raw token was printed, saved or uploaded.

Issuer, audience, repository case, environment and ref all matched. The only compared mismatch was the subject:

- Recorded owner-confirmed trust: `repo:PolitisUK/pcip:environment:bedrock-audit`
- Observed: `repo:PolitisUK@307562415/pcip@1307661072:environment:bedrock-audit`

The observed immutable subject has no workflow-specific component. The proposed corrective action is to replace only the audit role trust's exact sub condition with this observed value, retaining StringEquals, the provider principal, STS audience, read-only permissions and environment protections. This is for `arn:aws:iam::989524731482:role/CitizenCentricGitHubBedrockAuditReadOnly`, not the separate Azure staging runtime role. No AWS correction or further audit was performed or authorised by this diagnostic.

The active workflow file is removed by the cleanup change; tests assert its absence and preserve its reviewed single-run protections in an inert fixture. Reintroduction or another token diagnostic requires separate authorisation.

## Current proposed trust template

On 30 November 2026 the owner confirmed the AWS audit role trust was updated to the observed immutable subject. The separate repository PR updates github-audit-trust.proposed.json and tests to match that observed value; this does not apply or read any AWS configuration. Tests preserve the historical legacy mismatch as an explicit regression while requiring the immutable subject for the current template. The diagnostic workflow remains retired and no new OIDC diagnostic is authorised.

Protected AWS audit run 46373495456 on 30 November 2026 authenticated successfully and independently verified account 989524731482 after the owner applied the trust correction. Metadata collection nevertheless failed its IAM/model/privacy checks; see GITHUB_AUDIT_SETUP.md for the exact remaining blockers. Successful GitHub authentication does not establish Azure runtime federation or approve AI activation.
