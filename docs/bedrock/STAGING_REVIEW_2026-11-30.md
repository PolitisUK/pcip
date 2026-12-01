# Citizen Centric Bedrock — consolidated review and next-stage blockers

**Historical review — superseded for execution status by [the protected audit outcome](AUDIT_OUTCOME_46415870012.md). PR #190 has since merged and the single audit has run; the observations below are preserved as the pre-run record.**

30 November 2026. This report supplements [STAGING_PREPARATION.md](STAGING_PREPARATION.md) and records the subsequent authorised review. It distinguishes live observations, historical account evidence and proposals. **No IAM correction or additional protected AWS audit has been performed in this stage.** The newly authorised single audit execution remains unused. PR #189 remains draft; PR #182 remains unmerged.

## 1. Verified findings

### Repository and execution protections

PR #189 head `d02146853e2bb9d60851bee84f1edd84fe878197` was reviewed, including the plan, all JSON proposals, trust renderer, collector, workflow and tests. Its five checks passed: backend 697 passed with 87% coverage, PostgreSQL four passed, offline 66 passed, security and Docker build/smoke passed. The local offline suite was rerun: 66 passed.

The live `bedrock-audit` environment still requires reviewer PolitisUK; prevent self-review is off as authorised for the sole administrator; administrator bypass is off; only main is permitted, with zero permitted tags. No environment secrets or variables are present. The workflow is manual-only and also checks `refs/heads/main`. No protections were altered.

Main remains `29edab3c4f80cc3aebe743169c7d7201f1a3b786`. It has the old collector, which discards generic AWS error codes. PR #189's improved collector and expanded session allowlist are not on main. Running that draft branch would violate the existing workflow/environment restriction. Running unchanged main again would not recover the missing Milan/Spain codes.

A separate, five-file [audit-only draft PR #190](https://github.com/PolitisUK/pcip/pull/190) has therefore been prepared on `codex/bedrock-audit-diagnostics`. It extracts only the collector, audit permission proposal, session allowlist, tests and policy-review document. It contains no Azure configuration, runtime permission policy, application changes, model agreement, deployment or AI activation. Its local audit/OIDC suite passes 53 tests, including checks that every audit grant is metadata-only. Its merge requires approval; no merge has been performed. CI results are recorded in the PR description when complete.

### Azure Entra investigation

The signed-in tenant is Politis, `dcfddcfb-bdb4-473d-b8bc-30527ff788fc`. The staging system identity remains the previously verified identity:

| Field | Confirmed value |
| --- | --- |
| App Service | `citizencentric-pcip-stg-ceflpyg7` |
| Resource group / subscription | `rg-pcip-prod` / `fcc2b24e-3b8f-4997-b3f3-10dd9801acff` |
| Identity principal/object ID | `fa7964be-3adf-4978-a8cd-af595297baf1` |
| Managed-identity application/client ID | `b2743846-9cb1-4cca-a775-e29e229be45d` |
| Previously verified type | System assigned; no user-assigned identities attached |

The **All applications** tab in App registrations was inspected in this stage: seven registrations were shown. They were citizentric-smtp; github-pcip-deploy; github-pcip-production-deploy; github-pcip-production-operations; github-pcip-staging-deploy; Politis Civic Intelligence Platform; and Tresorit for Outlook. None was designated as the proposed Bedrock staging federation audience. This closes the earlier inventory gap, but is not an assertion that every registration's custom roles and hidden purpose were exhaustively audited.

The existing **Politis Civic Intelligence Platform** registration has client ID `26993fcb-bbf4-4302-bc60-c104dbee61e5`, application object ID `9c05dd13-768b-40c4-a12c-517c1b488c1d`, tenant above, and single-tenant account type. Its Overview shows **Add an Application ID URI**, rather than a configured API URI. It is not a verified existing audience for the proposed `api://<GUID>` federation contract. No existing application was repurposed and no secret page/value was opened.

**Actual staging token issuer, audience, subject, caller claims and AWS exchange remain unverified.** No raw token was requested, printed, uploaded or retained. Public issuer discovery from the previous phase is not a workload-token capture. The directory principal ID and client ID must not be substituted for the token's `sub` and resource `aud` claims.

### AWS account evidence and current access

The last authenticated account evidence remains protected [run 46373495456](https://github.com/PolitisUK/pcip/actions/runs/46373495456), 30 November at 07:25 UTC. It verified account `989524731482` and GitHub authentication as `CitizenCentricGitHubBedrockAuditReadOnly`. The ACTIVE London-source profile returned the seven provisionally accepted UK/EU destinations. The exact proposed runtime role and Entra provider returned NoSuchEntityException.

| Regions | Last confirmed metadata result; not a fresh account read |
| --- | --- |
| London, Ireland, Paris, Frankfurt | Availability/entitlement/authorization read; agreement NOT_AVAILABLE; retention and logging reads denied |
| Stockholm | Agreement NOT_AVAILABLE; retention inherit; invocation logging unconfigured |
| Milan and Spain | Generic ClientError for availability, retention and logging; underlying codes lost |

During this stage, `https://console.aws.amazon.com/iam/` returned **Site Unavailable / Unable to access this site**. One reload returned the same page. The observed page does not identify the cause; no claim is made that it is bot detection, a broken AWS account or an IAM configuration failure. No alternate console route or network workaround was attempted. There is no callable AWS administration connector or authenticated AWS CLI session in this workspace.

## 2. Outstanding blockers

1. **Saved AWS policy cannot be inspected or corrected from the available console session.** The existing audit role is intentionally unable to write IAM. A checked-in proposal does not establish the saved inline/attached policy, boundary or SCP. Replacing it blindly would not be a verified minimum correction.
2. **The necessary diagnostics are not on main.** Keeping #189 draft is respected. Separate approval of the narrowly scoped audit-only PR #190 is needed before using the single authorised protected run with the improved collector. No approval to merge #189 is being sought.
3. **The intended Entra resource audience is not established.** Its appId/service-principal ID and an approved assignment are missing. Azure read-only authorisation does not permit creating that audience or changing assignments.
4. **No actual staging token evidence/execution route.** This workspace cannot obtain the App Service's system-identity token. The unmerged PR #182 probe is not deployed; no deployment, SSH enablement or new shell resource was used to run it.
5. **Regional error causes remain unresolved.** Access denials establish failed authorization, not the exact policy layer. Milan/Spain errors cannot be diagnosed as region opt-in, API support or permissions without new safe error evidence. No region enablement is justified yet.
6. **Explicit retention and model agreements are not verified account-wide.** The previous audit remains a failed privacy/access gate, not evidence that research content has been retained. No research content or model request was sent.

## 3. Exact configuration changes and security implications

### Currently authorised scope: audit role only

The target is exactly:

`arn:aws:iam::989524731482:role/CitizenCentricGitHubBedrockAuditReadOnly`

The proposed audit delta against main's checked-in baseline is:

| Change | Exact scope | Security implication |
| --- | --- | --- |
| Extend four existing IAM reads | `iam:GetRole`, `iam:ListRolePolicies`, `iam:GetRolePolicy`, `iam:ListAttachedRolePolicies` on the exact audit role ARN; retain the existing exact staging-role scope | Reveals the audit role's trust/policy/boundary metadata for diagnosis; cannot edit IAM or retrieve credentials |
| Add region metadata read | `ec2:DescribeRegions`, Resource `*`, `aws:RequestedRegion=eu-west-2` | Reveals account region opt-in metadata; does not permit describing instances, enabling regions or creating/modifying resources |
| Amend the explicit deny exception | Add only `ec2:DescribeRegions` to `DenyEverythingExceptMetadata.NotAction` | Required for that read to work; every invocation/content/configuration operation remains outside the exception and explicitly denied |
| Align workflow session policy | Add only `ec2:DescribeRegions` | A session policy can narrow role permissions, not grant permissions absent from role/boundary/SCP |

The complete reviewed policy is [github-audit-permissions.proposed.json](github-audit-permissions.proposed.json); the application procedure and minimal delta are also in audit-only PR #190's `docs/bedrock/AUDIT_PERMISSION_REVIEW.md`. The diagnostic collector requests only the seven identified regions. IAM does not provide a region-list resource ARN to constrain DescribeRegions' result set, so `Resource: "*"` is necessary for that read.

The two privacy-read actions, `bedrock:GetAccountDataRetention` and `bedrock:GetModelInvocationLoggingConfiguration`, were **already present in the baseline for all seven regions**. The two new diagnostic capabilities do not themselves guarantee those denials are fixed. A live-policy comparison may establish missing actions or a narrower regional condition; only that evidenced metadata-read mismatch should be corrected. Do not remove an existing boundary/SCP/deny or add invocation permissions to make a read pass.

**Confirmed by source review and offline tests:** this audit proposal does not permit InvokeModel, streaming inference, CountTokens, Marketplace subscriptions, IAM writes, retention/logging writes, region enablement or infrastructure modification. The saved effective policy is still unverified. IAM metadata will be present in a seven-day artifact; maintain appropriate artifact access. No token, credential value or research-content read is included.

**Excluded from this authorisation:** `runtime-inference.FUTURE-APPROVAL.json` intentionally contains invocation/token-count grants; `privacy-operator.FUTURE-APPROVAL.json` intentionally contains retention/logging writes. Neither is an audit correction; neither may be attached to the audit role or applied now. The metadata-only staging-role proposal is also a future Azure/AWS identity change, not approved by this read-only stage.

### Entra configuration required before exact AWS runtime trust can be final

The proposal remains a dedicated single-tenant audience, v1 access-token format, Application ID URI `api://<its assigned appId>`, Application-only role `Bedrock.Staging.Federate`, assignment required, and assignment only to principal `fa7964be-3adf-4978-a8cd-af595297baf1`. Reuse the existing system identity and leave the user-assigned identity selector unset. No client secret, static AWS key or new managed identity is needed.

This is a proposed change, not existing configuration and not applied. The exact audience appId and resource service-principal object ID must come from inspected or separately approved creation results. The current implementation's expected v1 issuer is `https://sts.windows.net/dcfddcfb-bdb4-473d-b8bc-30527ff788fc/`; actual token version/issuer must still be checked. Microsoft documents that the resource controls access-token version independently of the requesting endpoint.

After approved audience setup and a supported staging execution route, obtain a token with the actual managed identity, decode only in memory and keep only validated non-token claim fields. Check issuer/tenant, resource audience, subject, caller object/client IDs, version and time validity. Raw JWTs must never enter logs, files, screenshots, artifacts or GitHub. A local decode is not signature verification; AWS STS must verify the signature during the separately approved metadata-only exchange.

**No final token-derived AWS trust document can be certified yet.** The offline renderer in #189 accepts only a sanitised compatible v1 record and refuses missing, wildcard or invented values. A v2/azp token would require reviewed claim mapping and compatibility work; never force it into the v1 template. Do not trust a draft populated with the principal ID as a guessed subject.

Sources: [App Service identity](https://learn.microsoft.com/en-us/azure/app-service/overview-managed-identity), [token-version configuration](https://learn.microsoft.com/en-us/entra/identity-platform/reference-app-manifest), [AWS OIDC provider requirements](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_providers_create_oidc.html), [permissions boundaries](https://docs.aws.amazon.com/IAM/latest/UserGuide/access_policies_boundaries.html).

## 4. Manual intervention and separate approvals

| Item | What Thomas or an authorised administrator must do | Why |
| --- | --- | --- |
| Audit-only code | Review and separately authorise merging PR #190 after its final CI/security/no-deployment checks | The improved collector must be on main; #189 must remain draft |
| Saved AWS policy | Inspect/export only this audit role's inline/attached policies, boundary and relevant region-deny rules; compare against the exact proposal before any edit | The available AWS Console session cannot reach IAM; audit credentials cannot write their own policy |
| Minimum AWS correction | Have an authorised AWS administrator apply only the reviewed, evidenced audit delta while preserving the nonmetadata deny; verify the saved policy afterward | No live baseline was available for an automated safe diff/apply here |
| Protected audit | No renewed authorisation is requested for the already authorised single run; execute once after code and IAM prerequisites are ready, approve bedrock-audit, inspect artifact, stop without automatic retries | Preserve the single-run limit and existing environment protection |
| Entra audience/assignment | Give separate approval for the exact proposed dedicated audience and staging-only assignment after review | Current Azure scope is read-only; these are infrastructure/access changes |
| Managed-identity probe | Approve a supported existing staging execution route or a separately reviewed diagnostic mechanism | Portal identity metadata is not the application's bearer-token evidence |
| Model agreements and spending | Separately approve the actual account offer/FTU submission and a numerical fictional-evaluation budget | No agreement acceptance, model call or spend is authorised now |

Do not provide access keys, browser cookies, JWTs, connection strings, participant material or a general environment-variable export. IAM policy documents/role references are sufficient for policy comparison. No additional AWS administrative permission should be granted to the audit workflow merely to apply its own correction. Azure operations that become authorised can be undertaken directly where the existing portal access supports them; they do not automatically require Thomas to perform every click.

## 5. Contractual and data-protection considerations

### Confirmed public documentation, not account-specific sign-off

AWS's current retention documentation says explicit account/project mode `none` prevents durable request/response storage for supported models, and that settings are regional; unconfigured scopes inherit. The current guidance says there is no retention change for Claude models released before Fable 5. Sonnet 4.6 is not on the current AWS list of Anthropic models requiring all-traffic safety retention. These facts support investigating Sonnet 4.6 with explicit-none controls; they do not establish this account's actual settings. [Retention](https://docs.aws.amazon.com/bedrock/latest/userguide/data-retention.html), [model-specific abuse detection](https://docs.aws.amazon.com/bedrock/latest/userguide/abuse-detection.html).

The AWS apparent-CSAM image exception and legal obligations mean an absolute promise of no retention under every circumstance would be inappropriate. The proposed evaluation is text-only. Invocation logging is an independent CloudWatch/S3 content path: verify it is unconfigured in source and every destination, and separately inspect application/worker/telemetry behavior. Deleting a logging configuration does not erase historical logs. No such deletion or retention write is approved or performed here. [Invocation logging](https://docs.aws.amazon.com/bedrock/latest/userguide/model-invocation-logging.html).

The EU-labelled profile's observed destinations include the UK and six EU countries. AWS allows routing into non-opted-in destination regions, so region opt-in is not a geographic exclusion control. Use the exact profile/destination allowlist and recheck it before content-bearing operations. These are inference-processing boundaries, not proof of the location of all identity, billing, support or legal processing. [Profile behavior](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-profiles-support.html).

AWS's published Anthropic-on-Bedrock terms are version 18 August 2025 and incorporate provider terms/DPA and usage obligations. AWS Service Terms §50.12 covers third-party licensing, model-specific abuse controls and non-content provider usage metadata. The account's actual offer, accepted terms and any negotiated differences remain unverified. Do not treat a public terms page as an accepted contract or invoke to discover access: AWS documents that a first invocation can initiate subscription and imply EULA acceptance. Sonnet 4.6's runtime FTU requirement also remains an access prerequisite to review. [Model terms](https://aws.amazon.com/legal/bedrock/third-party-models/), [AWS Service Terms](https://aws.amazon.com/service-terms/), [model access](https://docs.aws.amazon.com/bedrock/latest/userguide/model-access.html).

Anthropic's current service-specific terms contain Covered Model and optional-program exceptions. Their generic existence does not establish that Sonnet 4.6 requires retention. Compare the actual model offer with AWS's model-specific documentation; seek supplier clarification if those leave a material conflict. Do not require a new trusted-access program or assume its conditions apply without evidence, and do not opt into development/training/data-sharing programs. [Service-specific terms](https://www.anthropic.com/legal/service-specific-terms).

The supplier review must distinguish the AWS-operated Bedrock path from direct Anthropic API and Claude Platform on AWS. Confirm the AWS contracting entity, DPA/UK addendum and relevant subprocessors; review the Anthropic terms/DPA to the extent incorporated/applicable. The complete baseline review and references remain in STAGING_PREPARATION.md. No legal amendment or supplier approval has been published.

### Synthetic testing and real research have different gates

For the first staging evaluation, recommend newly invented text with no real participant, customer, location-linked personal narrative or production identifier, rather than transformed research records. ICO guidance states that synthetic data outside identifiability is not personal data; deriving it from identifiable real data can still involve regulated processing or re-identification risk. Supplier contracts, account metadata, security and spending controls still matter. [ICO AI security/data minimisation](https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/artificial-intelligence/guidance-on-ai-and-data-protection/how-should-we-assess-security-and-data-minimisation-in-ai/).

Before real research use, separately complete controller/subprocessor instructions, lawful basis and any special-category condition, appropriate DPIA and transfer review, study-specific notices/consent as applicable, retention and human-review arrangements. Pseudonymisation does not make research anonymous. This is not a requirement to manufacture real-participant consents for a wholly fictional fixture. [ICO international-transfer responsibilities](https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/international-transfers/a-guide-to-international-transfers/what-are-our-other-key-uk-gdpr-obligations-in-the-context-of-international-transfers/).

## 6. Remaining sequence before synthetic-data staging tests

1. Review/approve audit-only PR #190, verify required CI/security/deployment checks and merge only under that separate approval; keep #189 draft and #182 unmerged.
2. Inspect saved AWS audit policies/boundary/SCP, confirm the exact minimal metadata correction and apply only that authorised correction through a functioning administrator route.
3. Use the single already-authorised protected audit once. Inspect safe codes/HTTP status, audit-role policy/boundary and seven-region opt-in data; resolve the outstanding privacy reads from evidence, not assumptions. Stop on unexpected failure; do not rerun automatically.
4. Separately authorise and establish the dedicated Entra audience/assignment, obtain actual staging claims and render the exact trust. Approve the dedicated metadata-only runtime role/provider and prove actual Azure-to-AWS authentication/renewal and wrong-identity denial without content.
5. Resolve model access/FTU/actual agreement review and approve any acceptance separately. Verify explicit-none retention and disabled invocation logging in all seven regions; any needed account-wide privacy setting change requires its own impact review and approval.
6. Approve a staging-only implementation delivery/execution plan, exact future runtime permission change and an expiring pricing/routing manifest. PR #182 is not authorised to merge or deploy under this stage. Verify logging/redaction, budgets, safe failure, source scoping and credential refresh before any model request.
7. Approve a numerical capped synthetic-data evaluation: named model/profile, invented text-only fixtures, bounded input/output/retries, tests/quality criteria and stop conditions. No real research content, caching, batch processing or unapproved fallback. Production remains excluded.

The current public London standard Regional CRIS planning rate remains the prior freshly retrieved USD 3.30/M input and USD 16.50/M output evidence in #189; recheck the actual offer before spend approval. A numerical cap has not been approved. General consent/legal publication for real studies is a later gate, rather than an excuse to substitute production research into this fictional test.

**Stage outcome:** review/preparation progressed; cloud execution is blocked. PR #189 remains draft; separate audit-only PR #190 is prepared for review. No audit permission correction, new audit execution, Azure change, deployment, AI enablement, model/token-count request, agreement acceptance or research-data transmission occurred. No raw token was obtained or retained.
