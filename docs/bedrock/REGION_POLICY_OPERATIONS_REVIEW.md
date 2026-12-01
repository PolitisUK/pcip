# Regional policy operations review — proposed changes only

1 December 2026. This review follows the owner's manual AWS inspection after protected audit 46415870012. No additional AWS API/audit execution or infrastructure change was undertaken. PR #189 remains draft; PR #182 must remain unmerged. The owner's reported facts below are **manual evidence**, not a new automated live verification.

## Confirmed manual evidence and its implications

| Owner-confirmed item | Recorded fact | Implication |
| --- | --- | --- |
| Organization / root | `o-ug9js5h5yt` / `r-ao9z` | A root-attached policy can affect all member accounts below that root |
| Regional policy | `p-232d8zg2`, `AdvancedModeRegionRestrictionSecurityControlPolicy`, attached at the root | This is the policy to inspect and prepare a narrow exception against; the audit-role policy itself does not need expansion |
| RegionFloor content | Its NotAction list lacks the two Bedrock privacy reads and `ec2:DescribeRegions` | Explains why an IAM Allow alone cannot cure the region-denied requests; the complete saved statement and other conditions are still needed before producing replacement JSON |
| ManagedAccount policy | Contains only `BlockOrgEscape` and `ProtectManagedRoles` | Preserve both guards and their attachment; they are not the proposed regional metadata correction |
| Budget deny | Unattached | Its mere existence does not make it effective; do not delete, edit or attach it for this work |
| Milan / Spain | `DISABLED` | Direct regional credential-recognition failures are consistent with absent regional IAM propagation; do not interpret this as an excluded inference destination |

These observations make the regional-policy explanation much stronger than the previous hypothesis. A post-change success has not yet been established and no new audit is authorised by this document. Do not invent the selected-region value or a complete JSON document from the policy name.

## Can an AWS-created advanced-mode policy be edited?

**Yes, AWS documents editing the regional restriction policy after advanced features are activated.** The Control Tower troubleshooting guide specifically treats that regional SCP as editable like another SCP after activation. The Account Management guide also documents management-account edits through AWS Settings. An AWS-created policy is not automatically equivalent to an immutable AWS-managed policy.

Before a later authorised edit, verify the policy identity/ARN, type and `AwsManaged` classification where exposed. A genuinely AWS-managed policy cannot be modified or deleted. If the console/API classifies this exact policy as immutable, lacks an edit capability, or returns a protected-policy restriction, stop and ask AWS rather than detaching/deleting safeguards. The numeric policy ID and human-readable name alone do not prove the classification.

Sources: [AWS regional SCP editability](https://docs.aws.amazon.com/controltower/latest/userguide/troubleshooting.html), [post-activation policy edits](https://docs.aws.amazon.com/accounts/latest/reference/remove-org-policies.html), [AWS-managed policy distinction](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_reference_available-policies.html).

## Overwrite, concurrency and root-level risk

AWS's supported editing procedure is evidence that a customer change is permitted. It is **not a promise that no administrator, automation or future service operation can subsequently replace the content**. No unconditional never-overwritten guarantee was located in the reviewed official documentation. If an account-specific lifecycle guarantee is required, request AWS confirmation. Do not disable role management or other AWS governance to try to prevent hypothetical overwrites.

Organizations UpdatePolicy supplies an entire replacement Content value; it is not a patch to one statement. The API has no caller-supplied expected document hash/version precondition. A local expected-hash check protects the prepared proposal against the wrong baseline, but does not make a later console/API save an atomic compare-and-swap. Coordinate the change window, re-read immediately before saving, and stop if content or attachments differ. Keep name/description unchanged unless separately approved.

For a future approved operation, retain the original complete JSON, policy identity, attachments and SHA-256; review the candidate diff offline; re-read the saved document after the operation and compare its full content with the approved candidate. Retain the timestamp and existing CloudTrail UpdatePolicy evidence. Check for later changes using existing management-event history; new monitoring infrastructure, alerts or paid data stores require approval. A rollback is also a cloud write: prepare the exact original content and obtain its authority with the change, rather than automatically overwriting newer legitimate edits.

A content change at root `r-ao9z` takes effect for all attached/inheriting member accounts. Preserve every original action, condition and unrelated statement. The intended exception must be limited to audit role `arn:aws:iam::989524731482:role/CitizenCentricGitHubBedrockAuditReadOnly`, the two privacy reads in the seven reviewed regions, and DescribeRegions through London. Do not simply extend RegionFloor's general region list: that would relax many other service restrictions. A separate Allow does not override an existing explicit Deny. Any necessary statement split must preserve the denial for all other principals and operations.

Sources: [SCP update scope](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_policies_update.html), [UpdatePolicy request contract](https://docs.aws.amazon.com/organizations/latest/APIReference/API_UpdatePolicy.html), [SCP member-account scope](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_manage_policies_scps.html).

## Milan and Spain: enablement is a separate decision

The manually confirmed disabled state is consistent with the credential errors. Enablement propagates IAM data and can take minutes or hours; some services may lag `ENABLED`. Do not retry audits during propagation.

Region activation itself is free; subsequent services/resources can incur charges. It opens regional access account-wide under existing IAM permissions. Inspect existing automation before assuming no ancillary cost: GuardDuty organization policies, for example, can enable paid protection. No paid service creation is proposed.

Opt-in status is distinct from geographic inference routing. Bedrock can use destinations in an opted-out region. Thus enabling Milan/Spain is not automatically required to make the London inference profile route there; it would enable direct regional inspection/configuration needed by the current seven-region privacy-verification gate. Do not remove either destination or weaken that gate to avoid the decision.

Sources: [region effects, price and propagation](https://docs.aws.amazon.com/accounts/latest/reference/manage-acct-regions.html), [regional GuardDuty organization effects](https://docs.aws.amazon.com/guardduty/latest/ug/guardduty-organization-policies-how-it-works.html), [Bedrock routing and opt-in](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-profiles-support.html).

## Exact console routes for a later approved operation

**Inspection can be performed now under existing read-only authority; the edit/enable clicks below remain future instructions requiring approval.** Use an existing authorised management-account session, not the audit role or a project-root password.

### Regional metadata exception

1. Open [AWS Settings](https://settings.aws.com) → Projects → Manage this organization → Manage policies; or use the existing management-account Organizations console.
2. Verify organization `o-ug9js5h5yt`. Open Policies → Service control policies → `AdvancedModeRegionRestrictionSecurityControlPolicy`, ID `p-232d8zg2`.
3. Inspect the complete JSON and policy metadata; inspect attachment targets, including root `r-ao9z`. Preserve the original and hash. Reconcile all conditions with the offline reviewed candidate. Do not reconstruct missing content from AWS's public example.
4. **Only after approval of the exact full diff and backup:** Edit policy → replace Content with the fully reviewed candidate → validate JSON → review → Save changes. Do not change the policy name, description, attachment or another policy.
5. View the saved JSON and verify all changes match the approved candidate; retain existing management-event evidence. If unexpected content or denied operation occurs, stop rather than broadening permissions or rerunning the audit.

### Account-only Milan/Spain opt-in

1. In Organizations → AWS accounts, select **989524731482 / Happy Path**, then Account settings → Regions. Confirm the account ID before changing anything. Alternatively, with that exact member-account context, top-right account menu → Account → AWS Regions.
2. Record current `DISABLED` status for Europe (Milan) `eu-south-1` and Europe (Spain) `eu-south-2` and review existing regional automation/charge implications.
3. **Only after separate account-region approval:** select Milan → Actions → Enable → read the confirmation → Enable region. Repeat for Spain, preferably one at a time after the preceding operation completes. Do not select all regions or change another account.
4. Wait for the existing region status to reach `ENABLED`; the process cannot be cancelled while enabling/disabling. Do not infer completion from the region selector alone. Do not create model/resources or invoke anything to test activation.
5. If the Account settings page requires new trusted-access configuration or permissions not already available, stop and present that additional change for approval. Do not silently enable service access or attach new policies.

The metadata SCP proposal and two-region opt-in are independent approvals. Neither authorises account-wide retention/logging writes, model agreements, Azure changes, AI activation, charges, deployment or another audit.

Sources: [documented policy navigation](https://docs.aws.amazon.com/accounts/latest/reference/remove-org-policies.html), [member-account region console procedure](https://docs.aws.amazon.com/accounts/latest/reference/manage-acct-regions.html).

## Is AWS Support necessary?

There is no need to open a case merely because AWS originally created the regional policy: its supported post-activation editability is documented. The confirmed restriction and disabled regional status are actionable configuration findings. First obtain the exact saved policy and prepare its minimal exception; do not send another generic failed-audit report before doing that.

Ask AWS if this exact policy unexpectedly remains immutable, the actual policy lifecycle conflicts with documented editability, direct API access is still denied after an approved narrow correction and completed propagation, or explicit privacy controls cannot be verified in these destinations. Do not upgrade a support plan or submit a case without authority. If further account-specific reassurance is desired, the following targeted wording supplements the existing sanitized support draft:

> In organization o-ug9js5h5yt, root r-ao9z has policy p-232d8zg2, AdvancedModeRegionRestrictionSecurityControlPolicy. Advanced features are active. Please confirm the supported customer-management lifecycle for this policy: can its regional metadata restrictions be edited in place, and can any AWS-managed reconciliation subsequently replace customer edits? If reconciliation can occur, which operation triggers it and what supported preservation mechanism applies? We intend only a principal/action/region-limited metadata exception; the audit IAM policy and ManagedAccount safeguards will remain unchanged. No infrastructure or agreement changes are authorised by this question.

Keep any AWS answer with the exact policy baseline/change review. A documentation silence about future reconciliation is not an affirmative guarantee that overwrites are impossible.
