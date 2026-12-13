# Citizen Centric Bedrock — consolidated staging implementation plan

Updated 13 December 2026 after the owner-provided saved SCP read-back and the single authorised protected audit **49156058918**. See [the complete new outcome and preserved evidence](AUDIT_OUTCOME_49156058918.md). The audit authenticated and collected metadata but failed closed on remaining privacy, agreement and runtime-federation gates; it was not retried.

**Current next step:** review [the next-stage approval package](NEXT_STAGE_APPROVAL_2026-12-13.md), including the offline-tested Azure claims probe and proposed London-source privacy scope. The previous seven-region privacy-write requirement was too broad; the current unmerged integration gate remains unchanged pending review. Resolve model agreements and the seven-location processing/governance requirements. The former regional read-denial blocker is resolved for the five enabled regions; no additional audit-role permissions are justified. **PR #189 remains draft; PR #182 remains unmerged.** No new cloud writes, audit execution, agreement acceptance, spending, deployment or AI activation is authorised by this plan.

## New confirmed findings and proposed amendment

Thomas confirmed policy **AdvancedModeRegionRestrictionSecurityControlPolicy**, **p-232d8zg2**, attached to root **r-ao9z** in organization **o-ug9js5h5yt**. RegionFloor omits the two privacy reads and DescribeRegions. ManagedAccountSecurityControlPolicy contains only BlockOrgEscape and ProtectManagedRoles; the budget-deny policy is unattached. Milan and Spain are both disabled. These are owner-confirmed manual facts, not a new API run.

The [exact RegionFloor amendment scope and offline generator](REGION_FLOOR_AMENDMENT.md) preserves other principals, accounts, operations and statements. Only the exact audit role in account 989524731482 receives the two privacy-read exceptions in seven regions and DescribeRegions through London. No IAM audit-role expansion is proposed. **The complete Content has now been supplied and the baseline blocker is resolved.** The replacement is 7,315 compact characters and preserves the two US statements exactly. See the 13 December release review for canonical hashes, test evidence and the full files. The owner subsequently supplied matching saved Content and authorised audit 49156058918. Organizations policy attachments were not independently read through that audit.

The [operations review](REGION_POLICY_OPERATIONS_REVIEW.md) documents AWS-supported editing after activation, the absence of an unconditional anti-overwrite guarantee, exact console instructions, separate Milan/Spain account-wide implications and conditional Support wording. Support is not necessary merely because AWS created this policy. The Azure review now includes the exact existing administrative Graph scopes and privileged SCM preflight; no new consent or RBAC is proposed.

The SCP application/read-back and approved post-change audit are complete. No further protected audit is authorised. Milan/Spain direct reads remain unverified; any region activation needs separate approval. Continue from the existing Azure and governance approval packages rather than repeating the completed account investigation.

## Current decision and evidence

Audit-only PR #190 merged at `ae6095660fe5180eaf32d903884b6db2e275b7b1` after passing CI/security/deployment-trigger review. Its original protected audit and the separately authorised 13 December post-SCP audit authenticated successfully, collected metadata and failed closed on unresolved gates. Neither execution was automatically retried. The saved audit role policy and immutable-subject trust match the reviewed proposals. Main-only/manual-review/no-administrator-bypass protections were verified. **No further audit-role permission expansion is proposed.**

| Evidence | Current status |
| --- | --- |
| AWS account and audit role | Verified: `989524731482`, `CitizenCentricGitHubBedrockAuditReadOnly` |
| Current authenticated AWS baseline | [Latest outcome and preserved metadata](AUDIT_OUTCOME_49156058918.md), timestamp 13 December 19:54 UTC |
| Runtime identity in AWS | Exact proposed role `citizen-centric-bedrock-staging` and Entra provider returned NoSuchEntity; differently named resources were not inventoried |
| Source profile | ACTIVE `arn:aws:bedrock:eu-west-2:989524731482:inference-profile/eu.anthropic.claude-sonnet-4-6` |
| Actual destinations | London `eu-west-2`, Ireland `eu-west-1`, Paris `eu-west-3`, Frankfurt `eu-central-1`, Stockholm `eu-north-1`, Milan `eu-south-1`, Spain `eu-south-2`; all use `anthropic.claude-sonnet-4-6` |
| Model agreement | NOT_AVAILABLE in the five readable regions; Milan/Spain unverified |
| Privacy | All five enabled regions: retention `inherit`, invocation logging unconfigured; Milan/Spain unverified |
| Regional failures | Prior privacy AccessDenied and London DescribeRegions denial resolved; all opt-in states read. Milan/Spain not opted in and direct reads still UnrecognizedClientException 403 |
| Fresh AWS Console attempt | On 1 December, the exact Organizations policy route displayed Site Unavailable / Unable to access this site, browser-route HTTP 403. The full saved Content was not retrieved; the owner's manual findings are retained separately |
| Azure evidence | Earlier live inspection on 29/30 November; not refreshed through authenticated Azure calls in this stage. IDs below are prior verified evidence, not new token claims |
| New work in this stage | One separately approved protected metadata audit, evidence comparison and outcome/roadmap update; no cloud writes or model calls |

The seven inference destinations have provisional geographical acceptance, conditional on satisfactory privacy/contracts/governance. This is not permission to enable regions, grant invocation, accept terms or activate AI. The earlier [pre-audit staging review](STAGING_REVIEW_2026-11-30.md) is historical; use this plan and the audit outcome for current execution status.

## Workstream findings and detailed instructions

| Workstream | Review document | Principal result |
| --- | --- | --- |
| AWS restrictions | [AWS_ACCOUNT_DIAGNOSIS.md](AWS_ACCOUNT_DIAGNOSIS.md) | The root attachment and missing metadata exemptions are now confirmed manually; preserve the complete saved policy through the reviewed amendment generator |
| Azure federation | [AZURE_FEDERATION_APPROVAL.md](AZURE_FEDERATION_APPROVAL.md) | Exact dedicated audience/app-role/assignment proposal and supported main-container claim-observation route; assigned app IDs and actual subject remain unknown |
| Model and governance | [MODEL_GOVERNANCE_APPROVAL.md](MODEL_GOVERNANCE_APPROVAL.md) | Exact FTU/agreement inspection, shared-account privacy implications, proposed USD 5 evaluation cap and contractual/data-protection gates |

The owner has now confirmed the root-attached regional policy and missing metadata exemptions. After the owner applied the tested amendment, the previously denied metadata reads succeeded in audit 49156058918. The confirmed disabled status of Milan/Spain is consistent with the separate credential-recognition failures. Direct regional failures do not exclude either destination from cross-region inference. See the detailed account investigation for the discriminating evidence and conditional Support draft.

AWS's advanced-feature documentation also states that earlier project spend limits are removed. Do not rely on a former project spend limit as the evaluation's stop control. Existing billing/account settings were not inspected in this stage. Sources: [post-activation project policies](https://docs.aws.amazon.com/accounts/latest/reference/scps-and-rcps-for-projects.html), [activation consequences](https://docs.aws.amazon.com/accounts/latest/reference/activate-advanced-features.html).

## Prioritised execution plan — reduce handoffs and audit iterations

| Order | Concrete action | Owner / authority | Completion evidence |
| --- | --- | --- | --- |
| 1 — completed | Owner applied/read back the tested SCP; one protected metadata audit completed and failed closed on remaining gates | Owner-confirmed saved policy and authorised audit 49156058918; no automatic retry | Five-region privacy reads and London DescribeRegions now succeed; preserve [latest outcome](AUDIT_OUTCOME_49156058918.md) |
| 2, parallel | Review/approve the exact **Entra audience and staging-only assignment package A**, plus **one main-container claim observation package B** | Separate approval required. Assistant can use existing authorised UI/Graph/SCM access where available; administrator handles only inaccessible directory/assignment/session step | Read-back of new actual app/object/resource IDs and one seven-field validated claim record; no AWS/model call |
| 3 | From the actual AWS policy, prepare only the evidenced remediation; from actual Azure claims, render exact AWS provider/trust and initial metadata-only role/boundary | Preparation can proceed directly once evidence exists; cloud application requires separate approval | Reviewable exact diffs; preserve wider regional/security controls and keep audit/runtime identities separate |
| 4 | Resolve model agreement/FTU and shared-account privacy-impact decisions together, without first-use invocation | Owner/procurement/account owners approve exact offered agreement and account impacts before any submit/write | Approved offer/version/entity/use-case; explicit account workload inventory; exact per-region privacy change list |
| 5 | After approved configuration, perform **one planned combined metadata verification** of account restrictions, all seven privacy destinations, agreement state and Azure runtime authentication/renewal as supported | New explicit execution approval required; no execution implied by this document. Use the dedicated runtime role for Azure proof, never the GitHub role | Successful actual Azure-to-AWS proof and complete privacy/routing evidence, with no invocation permissions or content |
| 6 | Review isolated staging release/execution and inference permissions, then approve the capped fictional-text evaluation | Separate code/release, spend and inference approval. PR #182 stays unmerged under current authority | Bounded synthetic results, human assessment and cost record; no production activation |

Do not use protected AWS audits to discover an Entra audience or model terms, or repeat them before an identified restriction has an approved correction. Reuse the preserved artifact and existing CloudTrail history. If the manual evidence establishes an inherited deny, prepare a conditional action/region/principal-limited SCP exception for review; an additional IAM Allow cannot override it. Do not remove the SCP or add seven general allowed regions just to make metadata reads work. The supplied full baseline and tested SCP replacement are already preserved; do not recreate or broaden that amendment.

Support is conditional, not the first step: the [prepared case](AWS_ACCOUNT_DIAGNOSIS.md#aws-support-conditionally-necessary-draft-only) is appropriate if the organization administrator cannot inspect controls, effective permissions fail to explain reads, or AWS must clarify privacy controls for unenabled destinations. It has not been sent. Use an existing support entitlement; do not buy technical support. If RegionFloor and account opt-in status explain the results, resolve the reviewed configuration path before escalating.

## Exact Azure audience, identity and trust preparation

| Fixed item | Prior verified / proposed value |
| --- | --- |
| Tenant | `dcfddcfb-bdb4-473d-b8bc-30527ff788fc` |
| Subscription / resource group | `fcc2b24e-3b8f-4997-b3f3-10dd9801acff` / `rg-pcip-prod` |
| Standalone staging App Service | `citizencentric-pcip-stg-ceflpyg7` (UK South); do not target the production app or assume this is a deployment slot |
| Existing system identity principal | `fa7964be-3adf-4978-a8cd-af595297baf1` |
| Existing identity client ID | `b2743846-9cb1-4cca-a775-e29e229be45d`; evidence only, not a user-assigned identity selector |
| Dedicated resource app | `Citizen Centric Bedrock staging federation audience`; single tenant `AzureADMyOrg`, `api.requestedAccessTokenVersion=1` |
| API identifier | `api://<actual returned resource appId>`; unresolved until creation/verified reuse |
| Application-only role | `Bedrock.Staging.Federate`, ID `6dbd08f9-17fd-4f8c-9668-026d8ef312c6`, enabled |
| Resource service principal | Assignment required; only the existing staging principal assigned; actual resource object ID unresolved |
| Expected v1 issuer | `https://sts.windows.net/dcfddcfb-bdb4-473d-b8bc-30527ff788fc/`; public discovery previously verified, actual workload claim still unobserved |
| Initial AWS runtime role | `arn:aws:iam::989524731482:role/citizen-centric-bedrock-staging`; metadata-only policy and matching boundary, no inference/CountTokens/subscription/write permission |

The [Graph request sequence](staging-proposals/entra-federation-sequence.FUTURE-APPROVAL.json) is explicitly a non-executable proposal with unresolved returned IDs. It includes application creation, API URI patch, resource service-principal creation only if absent, assignment-required patch and one exact resource-side assignment. No new managed identity, client secret, certificate, redirect URI or workload Graph permission is proposed. Reconcile exact IDs/read back all changes; do not modify unrelated applications or memberships.

The proposed token observation uses the running **main app container**, with current Microsoft-supported terminal/`az webapp exec` tooling and existing access, after a separate privileged-execution approval. No new deployment, sshd, port, publishing password or shell resource is proposed. Availability for this app and the relevant security configuration remain unverified; do not enable a disabled terminal or weaken access restrictions. Only validated `iss`, `aud`, `sub`, `tid`, `oid`, `appid`, `ver` may be retained; raw tokens stay in memory and must not be printed, uploaded or saved. Local decoding does not verify a signature. Full controls and the exact staging command are in the Azure review document, not an instruction to run them now.

After actual claims exist, run the existing offline renderer `python -m scripts.render_bedrock_staging_trust <sanitised-seven-field-record>`. It refuses wrong identity/tenant/version, missing/invented subjects, wildcard audiences and raw-token fields. It produces the exact proposed OIDC provider and StringEquals audience/subject trust. Final populated trust cannot be certified before the assigned audience and actual subject are observed. V2/azp or non-UUID subjects require compatibility review. Do not substitute the principal ID for `sub`.

Future disabled App Service settings require separate approval because settings can restart the app: exact account/runtime ARN/tenant/audience/observed subject, `BEDROCK_ENABLED=false`, `BEDROCK_REGION=eu-west-2`, `BEDROCK_MODEL_ID=eu.anthropic.claude-sonnet-4-6`. Leave `BEDROCK_MANAGED_IDENTITY_CLIENT_ID` and `BEDROCK_POLICY_JSON` unset until their respective design/manifest conditions are met. Preserve all existing master gates/provider/settings. Requested STS sessions are 900 seconds; role MaxSessionDuration is 3,600 seconds, not 900.

## Model, privacy and evaluation decisions

Sonnet 4.6 via `bedrock-runtime` needs the appropriate Anthropic FTU and model agreement/payment/account prerequisites. Five NOT_AVAILABLE agreement results do not tell us which prerequisite is missing. The detailed model review supplies one console inspection sequence and proposed FTU wording. Do not accept an EULA or trigger an automatic subscription by invoking a model. Offer discovery does not justify expanding the already-verified audit role.

The required privacy target remains explicit account retention `none` and invocation logging unconfigured in the source and all seven destinations. **There is currently no retention console toggle:** the future control-plane payload is `PutAccountDataRetention` with `{"mode":"none"}`. Invocation logging is inspected under Bedrock → Settings → Model invocation logging. Both are regional **account** controls, potentially affecting unrelated/production workloads. Project overrides and existing logging owners must be inventoried before a change; this stage does not authorise those writes. Disabling a logging configuration does not purge old logs or govern Azure application telemetry. See [the account-impact review](MODEL_GOVERNANCE_APPROVAL.md#retention-and-invocation-logging-exact-controls-and-shared-account-impact).

Proposed first evaluation: **USD 5 application-authorised inference cap**, 20 wholly invented text fixtures, maximum 40 total attempts including retries, one in flight, at most 12,000 total input tokens and 1,200 output tokens per attempt, standard London-source EU profile, reasoning off and no images/audio/tools/caching/global fallback. At the retained public London rates (USD 3.30/M input, USD 16.50/M output), the planned worst-case model cost is **USD 2.376**. Before any execution, revalidate rates, prove input bounds, reserve full cost before dispatch, account for ambiguous timeouts, freeze a dated manifest expiring within 24 hours, and approve tax/FX/ancillary costs. This is a proposal, not spend authority or an AWS billing hard cap.

Contract review still needs the actual offered AWS/Anthropic terms and entities, supplier/DPA/UK-addendum chain, model-specific retention exceptions, non-content metadata and processing geography beyond inference. No agreement is accepted here. Wholly invented non-identifiable text is distinct from participant-derived material labelled synthetic. The latter does not become anonymous by changing its label. Before real research, separately resolve controller instructions, lawful basis/special-category condition, proportionate DPIA/transfer review, notices/consent, access/deletion and human review. The [model/governance document](MODEL_GOVERNANCE_APPROVAL.md) holds the detailed official sources and proposed quality rubric. No legal amendment is published.

## Reviewable configuration inventory

| Proposal / evidence | Scope and approval status |
| --- | --- |
| [entra-audience-create.FUTURE-APPROVAL.json](staging-proposals/entra-audience-create.FUTURE-APPROVAL.json) | Dedicated resource app creation body; not applied |
| [entra-federation-sequence.FUTURE-APPROVAL.json](staging-proposals/entra-federation-sequence.FUTURE-APPROVAL.json) | Complete Graph write sequence, unresolved actual IDs and explicit no-production/no-credential scope; not executable as-is |
| [runtime-metadata-only.proposed.json](staging-proposals/runtime-metadata-only.proposed.json) | Initial separate Azure runtime role and matching boundary; not attached |
| [runtime-inference.FUTURE-APPROVAL.json](staging-proposals/runtime-inference.FUTURE-APPROVAL.json) | Later exact profile/model-bound invocation and source-only CountTokens; not audit authority and not approved |
| [privacy-operator.FUTURE-APPROVAL.json](staging-proposals/privacy-operator.FUTURE-APPROVAL.json) | Separate one-time operator's account-wide privacy writes; impact review and separate approval required |
| [github-audit-permissions.proposed.json](github-audit-permissions.proposed.json) | Now verified against the saved policy; no further expansion proposed |
| [audit metadata](staging-proposals/audit-46415870012.evidence.json) / [policy comparison](staging-proposals/audit-46415870012.policy-comparison.json) | Preserved authenticated observations; no raw token or research content |
| [London pricing evidence](staging-proposals/london-pricing.evidence.json) | Public catalogue SKUs/digest; not an accepted account offer |

The existing future inference proposal separates profile-resource and profile-conditioned foundation-model grants. The metadata boundary must be replaced only after separate approval for inference; creating its role does not permit evaluation. Local JSON/structural tests cannot establish effective cloud authorization or contractual approval.

## Completion and remaining authority

This preparation is complete when the current plan, three detailed workstream documents, exact proposal sequence and conditional support wording are reviewable in draft PR #189, relevant offline/security/CI checks have passed and no execution beyond the authorised repository work has occurred. Root policy attachment/missing exemptions and Milan/Spain disabled status are now manually confirmed; the full baseline and candidate are now preserved and tested; live saved-candidate verification, model offer/FTU status and other shared-account workloads remain unresolved. Older 30 November investigation steps below are preserved for context; the 1 December amendment/operations review governs the current next action. Actual Azure audience/subject/runtime exchange remain unresolved until separately approved configuration and token observation.

No new protected audit, AWS/Azure infrastructure change, account permission expansion, model agreement acceptance, chargeable model operation, application deployment, AI enablement, research-data transmission or legal publication was performed in this stage. Production settings/data were untouched; this is not a fresh attestation of every production flag. PR #189 remains draft and PR #182 remains unmerged. Current CI results belong in the PR description so updating the report does not cause a reporting-only CI loop.
