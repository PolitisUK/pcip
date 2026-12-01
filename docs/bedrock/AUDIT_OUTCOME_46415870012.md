# Citizen Centric Bedrock — protected audit outcome

30 November 2026, 12:10 UTC (London). This is the current outcome following the earlier [staging review](STAGING_REVIEW_2026-11-30.md). PR #189 remains draft and PR #182 remains unmerged. **The single authorised audit was executed once and failed closed; it was not retried. Staging inference is not approved.**

## Execution and evidence

| Item | Verified result |
| --- | --- |
| Audit-only PR | [#190](https://github.com/PolitisUK/pcip/pull/190), merged after review and passing checks |
| Reviewed head | `f4c005f243882f5b3c69a777ee9e03a227390c2a` |
| Merge commit | `ae6095660fe5180eaf32d903884b6db2e275b7b1` |
| Final pre-merge checks | Five successful checks: backend, PostgreSQL migration checks, security, Docker and offline audit/OIDC checks |
| Test evidence | Backend 697 passed, four PostgreSQL-only skips, 87% coverage; PostgreSQL four passed plus upgrade/no-drift; offline 53 passed; dependency scan zero known vulnerabilities; Docker build, worker boundary and health smoke passed |
| Pre-merge CI | [46378963122](https://github.com/PolitisUK/pcip/actions/runs/46378963122) and [46378963197](https://github.com/PolitisUK/pcip/actions/runs/46378963197) |
| Post-merge CI | [46415772855](https://github.com/PolitisUK/pcip/actions/runs/46415772855), successful |
| Protected audit | [46415870012](https://github.com/PolitisUK/pcip/actions/runs/46415870012), run attempt 1, metadata step exit 1, artifact uploaded |
| Metadata timestamp | `2026-11-30T12:10:07.529637+00:00` |
| Artifact | `bedrock-aws-audit`, ID `15375729647`, [download page](https://github.com/PolitisUK/pcip/actions/runs/46415870012/artifacts/15375729647); expires 7 December 2026 at 12:10:14 UTC |
| ZIP SHA-256 | `1531fbe9f7bcaf112480abee7d6618d45949cdb47caabd8685310091c53cbd96` (downloaded bytes verified against GitHub digest) |
| Evidence copies | [Sanitised metadata JSON](staging-proposals/audit-46415870012.evidence.json) and [policy comparison](staging-proposals/audit-46415870012.policy-comparison.json) |
| Collector summary | 30 check entries: 13 read, 17 unverified; `metadata_collected_review_required`; zero inference calls and zero configuration changes |

The five-file PR changed only the metadata collector, workflow session allowlist, offline checks and audit policy documentation. Deployment/promotion/rollback/production-operation workflows were inspected and are manual. Main-push CI builds with image push disabled. The repository's webhook list was empty and its only installed GitHub app was ChatGPT Codex Connector. The merge did not dispatch an application deployment.

The live `bedrock-audit` environment required reviewer PolitisUK, allowed main only, permitted no tags and disabled administrator bypass. Prevent self-review remained off, as previously authorised for the sole administrator. No environment secrets or variables were present. The required environment review was completed before the audit job ran; no bypass was used. The workflow retained the exact audit role, main-ref guard, 900-second session, fixed metadata-only session policy and disabled credential retries. Collector SDK attempts were limited to one. No additional audit was dispatched.

## Live policy and authentication verification

AWS account **989524731482** and GitHub-to-AWS authentication succeeded using exactly:

`arn:aws:iam::989524731482:role/CitizenCentricGitHubBedrockAuditReadOnly`

The collector retrieved this role's trust, inline policy and permissions-boundary field. The saved inline policy `CitizenCentricGitHubBedrockAuditReadOnlyPolicy` is semantically identical to [the reviewed proposal](github-audit-permissions.proposed.json), ignoring statement/list order and optional `Sid` labels. The only textual difference identified is omission of the proposed `ReadRegionOptInOnly` statement label. It changes no permissions. The role reported no permissions boundary. Attached-policy enumeration succeeded; the collector did not include a separate attachment-count field, so this report does not assert a count from that field.

Confirmed security properties of the retrieved policy:

- The four existing IAM role-policy reads cover only the exact staging runtime and audit role ARNs.
- `ec2:DescribeRegions` is allowed with Resource `*` only through `aws:RequestedRegion=eu-west-2`; it is also present in the explicit deny's exception list.
- Both Bedrock privacy reads were already allowed for all seven listed regions; these grants are present live.
- The explicit deny continues to exclude all operations outside the fixed metadata allowlist. Invocation, token counting, subscriptions, IAM/configuration writes and region enablement remain denied by this role policy.
- The workflow's inline session policy permits the same metadata actions and cannot grant authority missing from the role or overriding controls.

The saved trust policy exactly matches [the immutable-subject template](github-audit-trust.proposed.json), including case, audience and subject:

```text
Provider: arn:aws:iam::989524731482:oidc-provider/token.actions.githubusercontent.com
Audience: sts.amazonaws.com
Subject:  repo:PolitisUK@307562415/pcip@1307661072:environment:bedrock-audit
```

This establishes GitHub audit authentication, not Azure workload authentication. The intended role `citizen-centric-bedrock-staging` and exact provider `sts.windows.net/dcfddcfb-bdb4-473d-b8bc-30527ff788fc/` each returned `NoSuchEntity` / HTTP 404. This confirms absence at those exact identifiers, not an exhaustive inventory of differently named resources.

## Exact inference profile and regional results

The ACTIVE source profile remains:

`arn:aws:bedrock:eu-west-2:989524731482:inference-profile/eu.anthropic.claude-sonnet-4-6`

It returned exactly the seven destinations below. Each corresponding foundation-model ARN is `arn:aws:bedrock:<region>::foundation-model/anthropic.claude-sonnet-4-6`. No inference request was made.

| Destination | Region | Availability metadata | Agreement | Account retention | Invocation logging |
| --- | --- | --- | --- | --- | --- |
| London, UK (also source) | `eu-west-2` | AUTHORIZED / entitlement AVAILABLE / region AVAILABLE | NOT_AVAILABLE | AccessDeniedException 403 | AccessDeniedException 403 |
| Ireland | `eu-west-1` | Same three successful availability fields | NOT_AVAILABLE | AccessDeniedException 403 | AccessDeniedException 403 |
| Paris, France | `eu-west-3` | Same three successful availability fields | NOT_AVAILABLE | AccessDeniedException 403 | AccessDeniedException 403 |
| Frankfurt, Germany | `eu-central-1` | Same three successful availability fields | NOT_AVAILABLE | AccessDeniedException 403 | AccessDeniedException 403 |
| Stockholm, Sweden | `eu-north-1` | Same three successful availability fields | NOT_AVAILABLE | `inherit`; fails the implementation's explicit-`none` requirement | Unconfigured; passes this logging check |
| Milan, Italy | `eu-south-1` | UnrecognizedClientException 403 | Unverified | UnrecognizedClientException 403 | UnrecognizedClientException 403 |
| Spain | `eu-south-2` | UnrecognizedClientException 403 | Unverified | UnrecognizedClientException 403 | UnrecognizedClientException 403 |

`ec2:DescribeRegions(AllRegions=true, RegionNames=<these seven>)` through London returned **UnauthorizedOperation / HTTP 403**. Consequently **this audit did not establish the account's opt-in status for any of the seven regions**.

Successful availability fields do not establish usable model access: the agreement field is separately NOT_AVAILABLE. An absent logging configuration in Stockholm proves only the current Bedrock invocation-logging configuration there; it does not establish absence of historical logs, other application telemetry or AWS operational metadata. `inherit` is neither explicit zero retention nor evidence that research content was retained.

## Diagnosis: established and unresolved

### Milan and Spain

The improved collector establishes a credential-recognition failure (`UnrecognizedClientException`), rather than the generic `ClientError` previously retained. Both are opt-in AWS regions according to AWS's region reference, but this account's status is unknown because the region lookup was denied. A disabled account region or regional credential/identity propagation problem is a plausible explanation, not a demonstrated root cause. No evidence here establishes that the Bedrock APIs or model are unsupported.

AWS documents regional STS tokens as valid across regions; global-endpoint token compatibility can differ. The workflow specifies London, but this artifact does not record the actual STS endpoint or the account's token compatibility. Do not assert a global-token cause without checking that evidence. Do not change account-wide STS preferences speculatively.

Importantly, AWS documents that cross-region inference may route into an opt-in destination even when the account has not enabled it. A failed direct regional metadata call does not remove Milan or Spain from this profile, and enabling those regions is not automatically a prerequisite for routing. Privacy assurance is still required for both destinations.

### Region lookup and four-region privacy denials

The retrieved role policy and reviewed workflow session allowlist both contain the required actions, resource scope and regions. No role permissions boundary was reported. Therefore the evidence does not support another missing-action correction to this inline policy. Simply adding the same grant again cannot explain the denials.

The remaining applicable policy layers, account/service restrictions and actual request context were not collected by this intentionally limited role. An SCP, another effective restriction, account-specific service eligibility or other service-side condition remains possible. The finite error codes do not identify the responsible layer. The API's documented AccessDenied category is not evidence of regional API unavailability. No exact denying policy has been identified, and no boundary/SCP removal is justified.

## Exact recommendations and approval sequence

1. **Keep the audit role policy as verified. No additional IAM grant is presently justified.** Retain the metadata deny, exact trust, main-only restriction and manual approval. Do not attach the future runtime or privacy-operator policies to the audit role.
2. **Use an existing authorised AWS administrator's read-only view to resolve the denied layer.** Inspect account region settings for Milan and Spain without enabling them. Correlate the 30 November 12:10 UTC EC2 and Bedrock failures with principal `CitizenCentricGitHubBedrockAuditReadOnly` and the `GitHubActions` session. Inspect applicable organization region restrictions/SCPs and request conditions for `ec2:DescribeRegions`, `bedrock:GetAccountDataRetention` and `bedrock:GetModelInvocationLoggingConfiguration`. Record the specific deny or missing allow before proposing a change. No request to create or send an AWS Support case is made here.
3. **Inspect existing STS authentication evidence.** Check the successful AssumeRoleWithWebIdentity event's endpoint/serving-region metadata and regional account status/propagation. Do not copy tokens, temporary keys, encoded authentication material or raw error bodies into GitHub. If administrative evidence still cannot explain a correctly allowed read, prepare a sanitised account/API-specific question for AWS before changing security controls.
4. **Approve only a demonstrated, narrow remediation.** If direct regional metadata requires account region activation, prepare that change and its security/governance consequences for review; do not enable automatically. If an organization policy is responsible, propose an action/region-limited metadata exception rather than removing the wider restriction. A new audit execution needs fresh approval: the single authorised run is consumed.
5. **Complete separately approved privacy and model prerequisites.** Verify account-level retention as explicit `none` and invocation logging disabled in the source and all seven destinations before this implementation can pass its gate. Any `PutAccountDataRetention` or logging-configuration deletion is a cloud write requiring separate approval and must use a separate operator, not the audit role. Deleting a logging configuration does not establish deletion of existing logs. Review Anthropic FTU, the exact model offer/EULA and payment/commercial prerequisites; do not invoke a model to discover or accept terms. Agreement NOT_AVAILABLE is a blocker, not proof of which prerequisite is missing.
6. **Resolve Azure federation separately.** The verified staging identity remains principal `fa7964be-3adf-4978-a8cd-af595297baf1`, client `b2743846-9cb1-4cca-a775-e29e229be45d`, tenant `dcfddcfb-bdb4-473d-b8bc-30527ff788fc`. A dedicated audience/assignment and a supported actual App Service execution route still need approval. Capture only validated non-token claims in memory, derive exact runtime trust from actual issuer/audience/subject, then perform a separately approved metadata-only STS exchange. Do not substitute object IDs for an unobserved subject. The proposed Azure runtime role is distinct from the verified GitHub audit role.
7. **Finish governance and the fictional-data test gate.** Keep the existing seven-country/region review, AWS contract/DPA and incorporated model-term assessment open. Confirm model-specific retention exceptions and geography guarantees without making an unconditional retention claim. Obtain a capped evaluation budget and approval for the isolated staging configuration/inference permissions before any wholly fictional-text evaluation. Real research data requires separate controller, privacy and transfer review. Existing JSON proposals in [STAGING_PREPARATION.md](STAGING_PREPARATION.md) remain proposals and were not applied.

No production setting/data was read or changed in this audit. Production AI was not enabled by this work; this is not a fresh live attestation of every production flag. No AWS/Azure infrastructure change, model/token-count call, research-data transmission, model agreement acceptance, paid resource creation, application deployment or legal publication occurred. The audit-only merge is complete; all further runtime/activation gates remain closed.

## Official references checked on 30 November 2026

- [AWS STS regional token validity](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_temp_enable-regions.html) and [regional status / CloudTrail endpoint fields](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_temp_region-endpoints.html).
- [IAM access-denied diagnosis](https://docs.aws.amazon.com/IAM/latest/UserGuide/troubleshoot_access-denied.html): multiple policy layers can apply; inspect the actual denying context.
- [Cross-region profile routing](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-profiles-support.html): opting out does not itself exclude a listed destination.
- [GetAccountDataRetention API](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_GetAccountDataRetention.html), [retention controls](https://docs.aws.amazon.com/bedrock/latest/userguide/data-retention.html), and [invocation logging](https://docs.aws.amazon.com/bedrock/latest/userguide/model-invocation-logging.html).
- [Model access prerequisites](https://docs.aws.amazon.com/bedrock/latest/userguide/model-access.html): FTU/agreement status and possible first-use subscription/EULA consequences.

The linked documentation explains general service behaviour. Account-specific findings above come from the preserved audit artifact; unresolved causes are explicitly labelled as such.
