# Audit-only diagnostic correction — review before applying

30 November 2026. Extracted from draft PR #189 so that its staging/runtime and
governance proposals can remain in draft. No application code, dependency,
migration, deployment or cloud setting is changed by this PR. Do not merge or
dispatch without the owner's approval of this separate PR.

## Exact proposed AWS delta

The target is only
`arn:aws:iam::989524731482:role/CitizenCentricGitHubBedrockAuditReadOnly`.
Compare its live inline/attached policies, boundary and relevant SCPs before
editing; the checked-in baseline is not proof of the saved policy.

Relative to the main-branch proposed policy:

1. Extend the existing four IAM reads (`iam:GetRole`, `iam:ListRolePolicies`,
   `iam:GetRolePolicy`, `iam:ListAttachedRolePolicies`) to this exact audit role
   ARN, retaining their existing access to the exact proposed staging role.
2. Add only `ec2:DescribeRegions` to the metadata exception in the explicit
   deny, and allow that action with `Resource: "*"` and
   `aws:RequestedRegion=eu-west-2`. The collector requests only the seven
   already identified UK/EU regions. IAM cannot restrict this action's returned
   region list by resource ARN. This reveals account region opt-in metadata;
   it does not allow EC2 resource enumeration or modification.
3. Align the protected workflow's session-policy allowlist by adding only
   `ec2:DescribeRegions`. The session policy cannot grant access absent from the
   role policy or override a permissions boundary or SCP.

The complete proposed policy is
[github-audit-permissions.proposed.json](github-audit-permissions.proposed.json).
It retains the explicit deny of every operation outside the finite metadata
allowlist. It does not exempt or permit model invocation, token counting,
Marketplace subscriptions, IAM writes, region enablement, logging/retention
writes, role chaining or infrastructure modification. Self-inspection can
place IAM trust/policy metadata in the seven-day audit artifact; it does not
read application secrets, token values or research content.

The existing proposed Bedrock grants already cover availability, retention
and invocation-logging reads in all seven regions. Do not claim the two new
diagnostic capabilities alone fix the previous privacy denials. Any mismatch
between the live policy and that baseline must be separately identified,
reviewed and limited to those metadata reads. Preserve applicable denies;
never remove a boundary or SCP to make the audit pass.

## Execution boundary

The live workflow is manual-only and refuses a ref other than main. Its
`bedrock-audit` environment remains manually approved, main-branch-only with
no tags and no administrator bypass. The exact GitHub immutable subject,
audience, audit-role ARN, 900-second session and credential-action retry
disablement are unchanged.

PR #189 remains draft. The old collector on main loses generic ClientError
codes, so running it again cannot supply the promised Milan/Spain diagnostic
evidence. This separate audit-only change needs review/merge approval before
the single newly authorised protected audit is dispatched. Do not run the
draft branch with bypassed branch restrictions, execute its code through an
unreviewed checkout override, or merge #189/#182 to enable diagnostics.

The collector retains only finite error enums and numeric HTTP status, never
messages, headers, request IDs or raw JWTs. Unknown codes become
`OtherClientError`. Region opt-in is evidence, not a residency guarantee:
Bedrock cross-region inference can route to non-opted-in destinations. Missing
or truncated reads still fail closed. No invocation client is constructed.

## Current access and review status

The AWS IAM Console returned Site Unavailable after one reload on 30 November.
No saved policy, boundary or SCP was inspected or changed in that browser.
No additional audit execution has been consumed by this preparation.

Before applying anything, an authorised AWS administrator must compare the
saved role policy with this exact proposal and identify any regional read
scope mismatch. A useful export contains only role trust, inline/attached
policies, boundary reference/document and applicable regional denial rules;
never include access keys, browser cookies, JWTs, connection strings or
participant content. Ordinary audit credentials are deliberately unable to
edit their own IAM policy.

References: [EC2 action scope](https://docs.aws.amazon.com/service-authorization/latest/reference/list_ec2.html),
[permissions boundaries](https://docs.aws.amazon.com/IAM/latest/UserGuide/access_policies_boundaries.html),
[Bedrock destination behavior](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-profiles-support.html).
