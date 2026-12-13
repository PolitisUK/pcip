# AWS account restrictions — targeted next-stage investigation

**Historical 30 November diagnosis: the [1 December operations review](REGION_POLICY_OPERATIONS_REVIEW.md) and [amendment preparation](REGION_FLOOR_AMENDMENT.md) record the owner-confirmed policy attachment and disabled-region findings. Do not repeat the completed manual checks.**

Prepared 30 November 2026. Research and proposed read-only instructions only. No additional AWS audit, cloud API call, policy change, region enablement, model call or support submission was performed for this document. The live account baseline is [protected run 46415870012](AUDIT_OUTCOME_46415870012.md); GitHub authentication and the saved audit policy are already verified. Keep the audit role unchanged.

The signed-in AWS IAM console route was attempted again in this stage. It displayed **Site Unavailable / Unable to access this site** with a browser-route HTTP 403; one reload was unchanged. No live account/organization policy or regional setting was therefore inspected. That browser failure is separate from the authenticated API error codes in the audit and does not identify the AWS policy denying the audit calls. No further AWS browser route or authentication workaround was attempted.

## Leading explanation: the inherited project regional policy

**Likely, not live verified:** an inherited regional SCP is the strongest explanation. AWS's published post-activation project `RegionFloor` policy exempts profile/model-availability reads, but not privacy reads or London EC2 reads when the selected region is elsewhere. Its allowed regions include the selected region and two US regions. If Happy Path selected Stockholm, this predicts the observed asymmetric results. The actual attachment, selected region and complete statement remain to be inspected.

AWS directs administrators to review `RegionFloor` after activation. Inspect Happy Path's management-account organization context. This hypothesis does not establish that its live policy equals the public example.

Sources: [post-activation managed policy example](https://docs.aws.amazon.com/accounts/latest/reference/scps-and-rcps-for-projects.html), [advanced activation consequences](https://docs.aws.amazon.com/accounts/latest/reference/activate-advanced-features.html), [AWS project/account model](https://docs.aws.amazon.com/accounts/latest/reference/sign-up-for-aws.html).

## Error interpretation and discriminating evidence

| Observed response | Most useful explanation to test | What would establish or reject it |
| --- | --- | --- |
| Privacy reads: AccessDeniedException 403 in London, Ireland, Paris and Frankfurt; Stockholm succeeds | Regional SCP/request-context restriction, especially the project RegionFloor pattern above | Saved applicable policy JSON, selected region and denied event context. If that policy excludes these reads, an IAM Allow cannot override the Deny |
| London ec2:DescribeRegions: UnauthorizedOperation 403 | The same regional deny; the required IAM/session action and London condition were already verified | Inspect the effective organizational restriction and existing EC2 event; do not grant EC2 wildcards |
| All three Milan/Spain reads: UnrecognizedClientException 403 | Disabled or still-propagating opt-in regions/credentials, before ordinary action authorization | Account region status and existing STS endpoint evidence. A policy denial alone does not establish why credentials were unrecognized |
| Five readable regions: agreement NOT_AVAILABLE | Missing/pending account-level offer or Anthropic prerequisite, separate from metadata authorization | Model catalog agreement/use-case status and existing Marketplace subscription; do not invoke to discover access |

The regional credential explanation for Milan/Spain is supported by AWS's account model: IAM data is not initially propagated into disabled opt-in regions. A global STS v1-token compatibility issue is an alternative, but the workflow specifies London and regional STS tokens are valid across regions. Confirm the actual successful STS endpoint before attributing the cause to tokens. Do not change global token preferences speculatively.

Source: [account region/credential propagation](https://docs.aws.amazon.com/accounts/latest/reference/manage-acct-regions.html), [STS token validity](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_temp_enable-regions.html).

Model access, privacy API support and IAM policy evaluation are different questions. The documented GetAccountDataRetention permission applies to this SigV4 control-plane call. The existence of separate Mantle/bearer-token permissions does not justify adding them to this audit. An AccessDenied response alone does not establish API absence or a model agreement cause. If verified organizational/request controls do not explain it, ask AWS about account/region-specific service authorization.

Sources: [GetAccountDataRetention API](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_GetAccountDataRetention.html), [Bedrock action reference](https://docs.aws.amazon.com/service-authorization/latest/reference/list_bedrock.html), [denial troubleshooting](https://docs.aws.amazon.com/IAM/latest/UserGuide/troubleshoot_access-denied.html).

## One manual evidence bundle, avoiding another audit iteration

These are view-only instructions for an existing authorised administrative session where automated access is unavailable. Do not click Edit, Save, Enable, Disable, Attach, Detach, Subscribe, Accept or Submit. No new credentials, console role, CloudShell storage, CloudTrail trail or paid event data store is needed.

| Priority | Exact console page and inspection | Safe evidence to retain |
| --- | --- | --- |
| 1 | [AWS Settings](https://settings.aws.com) → Projects → **Manage this organization** → **Manage policies**. This opens Organizations with the management-account context. Alternatively use the existing management-account session → AWS Organizations → AWS accounts → Happy Path / **989524731482** → Policies. Inspect SCPs attached to this account **and each parent OU/root**. Open policy details/JSON without editing. Find `RegionFloor` and any other regional/service denies | Management/member account relationship, policy IDs, attachment targets, complete relevant statements and the selected-region value. Record whether Stockholm is the selected region |
| 2 | With the Happy Path account context, top-right account menu → **Account** → **AWS Regions**. If only the organization view is available: Organizations → AWS accounts → **989524731482** → **Account settings** → **Regions**. Inspect Milan `eu-south-1` and Spain `eu-south-2` status; also note remaining five region statuses | Region and status only: enabled/disabled/enabling/disabling, with time. Do not enable regions or enable Account Management trusted access merely to open a page |
| 3 | [CloudTrail](https://console.aws.amazon.com/cloudtrail/) → **Event history**, London first → **30 November 2026 12:07–12:12 UTC**. **Remove the default Read-only=false filter.** Use one attribute at a time: Event name `DescribeRegions`, then `GetAccountDataRetention`, then `GetModelInvocationLoggingConfiguration`; or Event source `ec2.amazonaws.com` / `bedrock.amazonaws.com`. Inspect corresponding source/destination regions where records exist | Event time/name/region, finite error code, denying policy type/ARN if given, role/session issuer and relevant non-secret conditions. Retain a sanitised classification, not wholesale raw events |
| 4 | Same existing CloudTrail history → Event name **AssumeRoleWithWebIdentity** around the audit start. Look in London; if the actual event used the global endpoint, inspect US East (N. Virginia). Check `endpointType`, `awsServingRegion` and endpoint host evidence where present | Endpoint classification and region, role ARN and timestamp. Never copy the request token, temporary credentials, access-key ID or raw authentication material |
| 5 | If an administrator needs a policy cross-check, [IAM policy simulator](https://policysim.aws.amazon.com/) → Principal mode → exact audit role; metadata actions only; Resource `*`; set `aws:RequestedRegion` separately for London/Stockholm and privacy regions. Include SCP evaluation if supported/available. Do not modify live policies | Allow/deny/missing-context result and responsible policy category. Simulation is supporting evidence and can differ from live service/account behaviour; it is not a replacement audit or model test |

The organization policy listing at one target is not sufficient to exclude inherited restrictions. Review the full account-to-root path. SCPs constrain member-account identities; management-account identities are not constrained in the same way, so a management-account success would not prove the audit role is permitted. Do not test using a project root login: Builder-ID-owned project accounts do not have an ordinary recoverable root-user login.

Console instructions: [project policy navigation](https://docs.aws.amazon.com/accounts/latest/reference/remove-org-policies.html), [attachments at account/OU/root](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_manage_policies_info-operations.html), [SCP scope](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_manage_policies_scps.html), [region settings](https://docs.aws.amazon.com/accounts/latest/reference/manage-acct-regions.html).

CloudTrail Event history holds recent regional management events and initially hides reads; clearing the filter is essential for these metadata operations. Search one attribute plus a time range, not multiple simultaneous attribute filters. Absence of a recorded event is not proof that the operation was never attempted. Use existing history; do not create CloudTrail Lake or enable additional logging to pursue this investigation without approval.

Sources: [CloudTrail event-history filters](https://docs.aws.amazon.com/awscloudtrail/latest/userguide/view-cloudtrail-events-console.html), [STS regional/global event fields](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_temp_region-endpoints.html), [simulator limitations](https://docs.aws.amazon.com/IAM/latest/UserGuide/access_policies_testing-policies.html).

## Remediation decision after inspection

1. **If RegionFloor is confirmed:** prepare a separate exact SCP diff against its exported current JSON. The intended exception is metadata-only for the exact audit principal: the two Bedrock privacy reads in the seven approved regions and DescribeRegions through London. Preserve unrelated principals, regional controls and all invocation/write restrictions. A conditional exception may require splitting the existing Deny statement; review the full combined policy rather than appending an unrelated Allow (which cannot override an explicit Deny). Do not broaden its general allowed-region list to seven regions merely to obtain metadata: that could permit many other service actions. No SCP change is authorised here.
2. **If Milan/Spain are disabled or enabling:** this explains direct regional credential recognition more plausibly than missing IAM reads. Prepare any desired activation and account-wide consequences for separate approval; do not enable automatically. AWS can route cross-region inference into a listed opt-in destination even when this account did not enable it. These regions must remain in the privacy/governance gate; do not delete them from the profile inventory.
3. **If regions are fully enabled and the correct regional STS session is established:** inspect existing propagation/denial evidence, then escalate unexplained account/service behaviour to AWS. Do not respond by creating static keys, broadening audit permissions, weakening the explicit deny or issuing another diagnostic run.
4. **Only after the cause and an approved correction are recorded:** plan one combined evidence collection, covering opt-in, privacy, agreements and runtime identity prerequisites as appropriate. A new audit requires new approval. Opening this document or draft PR does not authorise one.

Source for the routing distinction: [inference-profile destinations and opt-in](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-profiles-support.html).

## AWS Support: conditionally necessary, draft only

An immediate support request is **not yet necessary** if the saved RegionFloor policy accounts for the denied operations and region status accounts for Milan/Spain. Those are inspectable configuration facts. Support becomes appropriate if the policies/status cannot be accessed by the organisation administrator, the regional metadata APIs remain denied despite verified effective access, or AWS must clarify zero-retention behaviour in unenabled inference destinations. Keep account-access assistance separate from technical service analysis. Use an existing support entitlement; do not upgrade a support plan or submit a case without approval. Basic Support permits account/billing cases but not technical cases.

Proposed console route: [AWS Support Center](https://console.aws.amazon.com/support/) → Create case. For account/management-access restrictions select the applicable Account and billing category; for unexplained Bedrock API behaviour use Technical only if the current plan supports it. Use general guidance severity for this blocked staging preparation, not a production outage. Verify current case labels in the signed-in console before submission.

### Prepared case text

```text
Subject: Read-only Bedrock regional privacy metadata denied after advanced-feature activation — account 989524731482

We are preparing a disabled staging integration. No model invocation, token-count request, research data or infrastructure change is involved in this investigation. Please help identify the effective account/organization/service authorization restriction without changing settings.

Account: 989524731482 (Happy Path project account; advanced features were activated by its owner).
Role: arn:aws:iam::989524731482:role/CitizenCentricGitHubBedrockAuditReadOnly
Session name: GitHubActions
Existing execution: GitHub protected read-only audit 46415870012, 30 November 2026 around 12:10 UTC, one attempt only.

STS authentication and account verification succeeded. The role's saved inline policy was retrieved and matches the reviewed metadata allowlist. It has no permissions boundary. The workflow session policy includes the same read actions; the role explicitly denies operations outside metadata.

Observed results:
- ec2:DescribeRegions through eu-west-2: UnauthorizedOperation, HTTP 403.
- bedrock:GetAccountDataRetention and GetModelInvocationLoggingConfiguration: AccessDeniedException, HTTP 403 in eu-west-2, eu-west-1, eu-west-3 and eu-central-1.
- The same two privacy reads succeed in eu-north-1 (retention inherit; invocation logging unconfigured).
- GetFoundationModelAvailability succeeds in those five regions; agreement status is NOT_AVAILABLE.
- All three Bedrock reads in eu-south-1/eu-south-2 return UnrecognizedClientException, HTTP 403.

The published post-activation project RegionFloor SCP appears capable of explaining the regional read pattern, depending on the account's actual selected region and attachments. We have not assumed that the public example is the saved policy.

Please identify whether the specific requests are restricted by an inherited project/organization policy, account region credential propagation, or Bedrock service/account authorization. Please also confirm the supported metadata-only method to inspect retention/logging for every destination in the London-source profile eu.anthropic.claude-sonnet-4-6, including any destinations not enabled for direct regional calls. We require explicit zero-retention assurance and no content invocation logging before any separately approved fictional-data evaluation.

We can provide sanitised applicable policy statements and existing event/request IDs through this private support case after administrator review. No raw OIDC token, temporary credential, connection string or participant material will be supplied. Do not enable regions, alter organizational policies, accept model agreements, change retention/logging, invoke models or create resources on our behalf. Please first explain the required narrow corrective action and its scope for approval.
```

The draft deliberately contains no invented policy ID, region opt-in status or root cause. Append only inspected facts and sanitised request identifiers in the private support channel; never commit unrestricted raw CloudTrail records to the public repository.

Support source: [case types and entitlement](https://docs.aws.amazon.com/awssupport/latest/user/case-management.html).
