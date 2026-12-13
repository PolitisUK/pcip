# Azure staging federation — configuration for approval

Updated 1 December 2026. Prepared after protected AWS audit 46415870012. **Proposal only: no Entra/Azure/AWS setting, token acquisition, runtime command or infrastructure change was executed.** This document supplements [STAGING_PREPARATION.md](STAGING_PREPARATION.md). PR #189 stays draft and PR #182 stays unmerged.

13 December continuation: reuse this exact design through [the next-stage package and offline-tested standalone claims probe](NEXT_STAGE_APPROVAL_2026-12-13.md). The single post-SCP audit verified GitHub authentication but still found the exact proposed AWS runtime role/provider absent. No live Azure claim observation or Azure setting change has occurred. The standalone probe does not depend on deploying PR #182.

## Fixed identity and unresolved identifiers

| Item | Value and evidence status |
| --- | --- |
| Tenant | `dcfddcfb-bdb4-473d-b8bc-30527ff788fc`, previously inspected live |
| Subscription | `fcc2b24e-3b8f-4997-b3f3-10dd9801acff` |
| Staging App Service | `citizencentric-pcip-stg-ceflpyg7`, resource group `rg-pcip-prod` |
| Existing system identity principal/object ID | `fa7964be-3adf-4978-a8cd-af595297baf1`, previously inspected live |
| Existing system identity application/client ID | `b2743846-9cb1-4cca-a775-e29e229be45d`, previously inspected live |
| New resource application | Proposed name `Citizen Centric Bedrock staging federation audience`; assigned appId/application object ID do not yet exist in verified evidence |
| New resource service principal | Assigned object ID unresolved; distinct from both the application object ID and the staging managed identity |
| New audience | `api://<actual new application appId>`; never use a made-up GUID as the audience |
| Actual token subject | Unobserved; do not derive from principal/client ID |
| AWS runtime role/provider | The exact proposed role `citizen-centric-bedrock-staging` and proposed Entra provider returned NoSuchEntity in audit 46415870012 |

The last directory inventory showed no Bedrock-designated audience; it did not establish that every application had been exhaustively audited for every purpose. Recheck for an exact, already-approved resource before creation, reconcile by verified IDs, and stop on unexpected duplicates. Do not repurpose the existing website, SMTP or deployment applications.

## Proposed configuration

Create one dedicated **single-tenant resource/API application**, rather than a new client identity. Retain the staging application's existing system identity. No new managed identity, client secret, certificate, delegated scope, redirect URI, Graph permission grant to the workload or production membership is required.

The create payload already prepared is [entra-audience-create.FUTURE-APPROVAL.json](staging-proposals/entra-audience-create.FUTURE-APPROVAL.json). Preserve:

| Setting | Exact proposal |
| --- | --- |
| `signInAudience` | `AzureADMyOrg` |
| `api.requestedAccessTokenVersion` | `1` |
| `identifierUris` after Entra assigns appId | One value: `api://<returned appId>` |
| Role ID | `6dbd08f9-17fd-4f8c-9668-026d8ef312c6` (proposed constant, not observed live) |
| Role display name / value | `BedrockStagingFederation` / `Bedrock.Staging.Federate` |
| Role members | `Application` only; enabled |
| Resource enterprise application | `appRoleAssignmentRequired=true` |
| Only role assignee | Principal `fa7964be-3adf-4978-a8cd-af595297baf1` |
| New credentials / requested API permissions | None |

The access-token version is controlled by the resource application, independently of the endpoint used to request it. Assignment-required prevents unassigned applications obtaining role-less tokens for this resource. App-only roles and resource assignment must be verified independently of Azure resource RBAC: adding a subscription role is not the proposed operation.

### Exact Graph change sequence — future approval only

Use an existing authorised administrative connection. Do not create an automation account, grant persistent directory-wide application permissions or provision Cloud Shell storage merely to run this sequence. The [request manifest](staging-proposals/entra-federation-sequence.FUTURE-APPROVAL.json) separates each write and the IDs it requires. Its `${...}` variables are deliberate unresolved values and it is not directly executable.

1. Confirm the tenant and staging principal/client IDs by read-only lookups. Find any exact existing audience by verified application identifiers; display names alone are not unique.
2. `POST https://graph.microsoft.com/v1.0/applications` with the approved create payload. Retain only returned `id` and `appId`, plus reviewed configuration. If approval does not cover creation, stop here.
3. `PATCH /v1.0/applications/{application-object-id}` with `{"identifierUris":["api://<returned-appId>"]}`. Do not patch the managed-identity service principal or production applications.
4. Inspect the enterprise application's service principal by that appId. Create it with `POST /v1.0/servicePrincipals`, body `{"appId":"<returned-appId>"}`, only if absent. A registration made in the portal may already have created it.
5. `PATCH /v1.0/servicePrincipals/{resource-service-principal-id}`, body `{"appRoleAssignmentRequired":true}`.
6. Read existing assignments. Create only the missing exact assignment through the resource relationship, which Microsoft recommends: `POST /v1.0/servicePrincipals/{resource-service-principal-id}/appRoleAssignedTo`, body below. Preserve every unrelated assignment. Unexpected assignees mean stop for review rather than automatic deletion.

```json
{
  "principalId": "fa7964be-3adf-4978-a8cd-af595297baf1",
  "resourceId": "<verified-resource-service-principal-object-id>",
  "appRoleId": "6dbd08f9-17fd-4f8c-9668-026d8ef312c6"
}
```

7. Read back the application, resource service principal and assignment; verify single tenant, v1 format, exact API URI, one Application-only role, assignment required and only the intended staging principal. Do not treat an HTTP write success as complete verification.

For the assignment operation, current Graph documentation specifies delegated `AppRoleAssignment.ReadWrite.All` plus `Application.Read.All` and an appropriate signed-in Entra administrative role. These are privileges of the existing administrative client/session, **not permissions to grant the staging resource or managed identity**. The new application must not be given those Graph permissions. Use an already authorised route or request the minimum administrative consent separately. The app/service-principal creation and update operations have their own Graph permission requirements; do not infer them from the assignment permission pair.

### Administrative permission preflight — operation by operation

The following is a review of **delegated work-account Graph access** for the existing administrative connection, not a permission-grant request. Check the actual client's consent and signed-in administrator's effective directory role before writes; neither was verified in this preparation. Azure subscription Owner/Contributor does not establish these Entra permissions.

| Approved future operation | Documented delegated Graph permission | Existing administrator requirement relevant to this proposal |
| --- | --- | --- |
| Create resource application | `AppRegistration.Create`; existing `Application.ReadWrite.All` is a higher-permission alternative | Tenant creation policy/default rights or an existing supported role, such as Application Developer |
| Patch resource API URI / v1 configuration | `Application.ReadWrite.All` | Existing ownership/default rights or an appropriate supported application-administration role |
| Create matching resource service principal | `Application.ReadWrite.All` | For a single-tenant app, the documented owner/Application Developer route or an existing suitable application administrator |
| Patch resource SP assignment-required | `Application.ReadWrite.All` | Existing supported application-administration authority for the resource SP |
| Assign its one custom application role | `AppRoleAssignment.ReadWrite.All` + `Application.Read.All`; the latter can be satisfied by the documented higher `Application.ReadWrite.All` alternative | An existing supported role such as Cloud Application Administrator; this is a custom resource role, not a Microsoft Graph app-role grant |

For a single already-authorised connection performing this whole sequence, `Application.ReadWrite.All` plus `AppRoleAssignment.ReadWrite.All` is the documented sufficient delegated scope combination; it avoids requesting an additional create-only/read-only scope merely to duplicate existing authority. **Do not consent those scopes automatically, give them to either workload principal, grant Directory.ReadWrite.All, or create a broadly privileged automation identity.** Prefer the already authorised administrative route; otherwise return the exact missing operation for separate approval. An application's ownership, API scope and the human's directory role are separate checks. Inspecting consent must not involve displaying the administrative access token.

The Graph request manifest now records this delegated administrative requirement per step. No application-only administrative execution identity is proposed. Before changing an existing service principal, read it back: Microsoft's update documentation notes that a PATCH can also refresh inherited application properties. Stop on unrelated differences rather than silently accepting or overwriting them.

### Console equivalent and the one likely manual operation

Entra admin centre → **Entra ID → App registrations → New registration**: use the proposed name, this tenant only, no redirect URI. In the registration, inspect **Manifest** for `api.requestedAccessTokenVersion=1`; **Expose an API** for `api://<returned-appId>`; and **App roles** for the exact Application-only role above. Under **Enterprise applications → the matching resource application → Properties**, set Assignment required to Yes only after approval.

The ordinary Users and groups picker is not a reliable route for assigning a managed-identity service principal. Use the exact Graph operation above through an existing administrative Graph/PowerShell/CLI session. If connector/browser permissions allow those operations after approval, the assistant can perform them and verify the IDs; otherwise an administrator performs only this bounded sequence. There is no reason to ask Thomas to copy tokens, secrets or broad policy documents between consoles.

## Actual staging-token claims without deployment or raw-token output

### Supported execution route

Microsoft documents a preview `az webapp exec` route (CLI 2.90.0+) and App Service → **Development Tools → SSH → Go** browser terminal. They proxy into the running main container without installing sshd, passwords or ports. Existing SCM authorisation/network access and a suitable image shell are still required; the browser requires `/bin/bash`.

First propose this **read-only** configuration preflight:

```bash
az webapp config show \
  --subscription fcc2b24e-3b8f-4997-b3f3-10dd9801acff \
  --resource-group rg-pcip-prod \
  --name citizencentric-pcip-stg-ceflpyg7 \
  --query sshEnabled
```

`sshEnabled` and applicable Azure policy govern access. If false, unknown or blocked, stop: **no enabling/configuration change is authorised**. No sshd requirement does not mean disabled SSH controls may be bypassed. No new RBAC grant, publishing authentication, access-rule change or compute resource is proposed.

For the same exact staging app, inspect **Access control (IAM) → View my access** and existing inherited assignments. Microsoft's Kudu RBAC requirement includes `Microsoft.Web/sites/publish/Action` at the app's scope; Reader alone does not establish terminal access. This capability can also authorise publishing, so it must not be described as a read-only role even though the proposed command is diagnostic only. Use existing effective rights; do not grant Owner, Contributor, Website Contributor or a new custom publish role to obtain the probe. Read-only inspection of `sshEnabled`, existing Azure policy and SCM network restrictions is separate from permission to execute a container command. No role, policy or access-rule change is proposed.

Exact proposed interactive command, **only after separate session/probe approval and satisfactory preflight**:

```bash
az webapp exec \
  --subscription fcc2b24e-3b8f-4997-b3f3-10dd9801acff \
  --resource-group rg-pcip-prod \
  --name citizencentric-pcip-stg-ceflpyg7 \
  --shell /bin/sh
```

Main app and Kudu containers are distinct. Generic Kudu `/api/command`, `--target kudu`, Cloud Shell identity or workstation login tokens cannot prove the staging workload identity. Interactive mode permits observing results; detached execute mode confirms acceptance without returning stdout/exit status.

**Availability, CLI version, existing permissions, `sshEnabled`, SCM reachability and shell support remain unverified for this specific app.** Nothing above was executed. If unavailable, prepare an alternative reviewed staging execution route and obtain separate approval; do not enable a terminal or deploy PR #182 automatically.

### Approved future one-shot probe contract

The existing main requirements include `azure-identity`; no new package installation is proposed. Run a reviewed Python program in the main container using `ManagedIdentityCredential()` **without a client-id selector**, requesting `api://<verified-audience-appId>/.default`. Never use DefaultAzureCredential, which could select an unintended credential. Do not import the full application or database configuration merely to obtain claims.

The probe must:

1. Confirm expected non-secret application identity/instance evidence without dumping environment variables. Require App Service's `IDENTITY_ENDPOINT` and `IDENTITY_HEADER` to exist, but never display either value. Disable HTTP/identity debug logging, tracing and exception-body output. Do not run `curl` whose standard output is the token response.
2. Obtain the managed-identity access token directly into process memory. Do not write a token file, shell variable, command argument, transcript, screenshot, log or artifact containing the JWT. The entered command contains code and the non-secret audience only. Disable core dumps for the process where supported.
3. Decode in memory and require `iss=https://sts.windows.net/dcfddcfb-bdb4-473d-b8bc-30527ff788fc/`, the exact expected audience and tenant, `oid=fa7964be-3adf-4978-a8cd-af595297baf1`, `appid=b2743846-9cb1-4cca-a775-e29e229be45d`, `ver=1.0`, an actual UUID-format `sub`, valid `nbf/exp`, and only the approved role in the `roles` claim. A mismatch emits a fixed blocked category, never the unexpected field/body.
4. Emit only the seven allowlisted non-token fields `iss`, `aud`, `sub`, `tid`, `oid`, `appid`, `ver` after validation. Keep the actual subject as observation, never synthesise it. Do not print the token, header, signature or additional claims. Retain sanitised output only in an appropriately access-controlled review record.
5. Close/discard credential objects and exit promptly. Python cannot promise cryptographic erasure of every memory copy; the guarantee is no intentional persistence or token output. Stop after the single approved attempt rather than silently looping or restarting the application.

A local decode is **not** cryptographic signature verification. It supplies evidence for the offline trust renderer, not proof AWS accepts the workload. After separate provider/role approval, AWS STS must verify the token signature/trust during a metadata-only exchange. Token issuance and role changes can be cached by the managed-identity service; allow documented propagation time and inspect assignment first instead of repeating unsuccessful probes or restarting the app to force refresh.

The existing unmerged `scripts/verify_bedrock.py` in PR #182 is not a substitute for this first claim-only step: it imports unmerged application code, expects a final policy/subject and performs AWS metadata checks. Do not deploy PR #182 just to discover a subject. No claim probe was run in this preparation.

## AWS trust and staging settings after claims are observed

Run the offline [trust renderer](../../scripts/render_bedrock_staging_trust.py) on the seven sanitised fields. It produces provider URL/client ID and exact `StringEquals` audience/subject conditions. No final populated trust can be certified until the new appId and actual `sub` have been observed. V2 tokens, `azp` audience mapping or non-UUID subjects require explicit compatibility review rather than changing the evidence to fit the current v1 contract.

The dedicated runtime role remains `arn:aws:iam::989524731482:role/citizen-centric-bedrock-staging`; it is separate from the working GitHub audit role. Initial permissions and a matching boundary use [runtime-metadata-only.proposed.json](staging-proposals/runtime-metadata-only.proposed.json), with no invocation, CountTokens, subscriptions or cloud writes. Create/attach operations require separate AWS approval. Role maximum session duration is 3,600 seconds; requested temporary sessions are 900 seconds. London regional STS is proposed.

Do not change App Service identity configuration: the existing system identity is already the intended principal. After separate App Service settings approval, propose `BEDROCK_ENABLED=false`, the exact runtime ARN/account/tenant/audience/observed subject, London source, and `eu.anthropic.claude-sonnet-4-6`. Leave `BEDROCK_MANAGED_IDENTITY_CLIENT_ID` unset, preserve existing master AI gates/provider/settings, and leave the policy manifest unset until separately approved. App settings can restart the app; no setting change is a prerequisite for the standalone claims probe.

## Smallest approval packages and intervention ownership

| Package | Exact scope | Execution ownership after separate approval |
| --- | --- | --- |
| A — Entra resource | One dedicated registration/resource SP, exact app role/URI/v1 format/assignment-required, one staging assignment | Assistant through existing authorised UI/Graph route where available; administrator only for inaccessible assignment/consent step |
| B — token observation | One supported main-container interactive session and one memory-only claim probe; no AWS call or persistent token | Assistant where existing SCM/network/RBAC access permits; otherwise administrator runs the reviewed bounded probe and returns sanitised fields only |
| C — AWS metadata runtime | Exact observed provider/client ID/trust, staging-only metadata role and boundary, 900-second sessions | Existing authorised AWS administration route; separate from audit role and from inference permissions |
| D — runtime proof/settings | Approved disabled settings if needed and one metadata-only Azure-to-AWS proof/renewal test after regional metadata restrictions are resolved | Assistant through an approved protected route; no deployment or model call implied |

Packages A and B can be approved together to reduce handoffs; perform B only after read-back confirms A. Prepare C from B's actual evidence before requesting its approval. Bundle later privacy/routing/runtime metadata verification only after AWS account restrictions are understood. This avoids using successive protected GitHub audits to discover Azure token prerequisites.

## Official sources checked on 1 December 2026

- [App Service system identity and internal token endpoint](https://learn.microsoft.com/en-us/azure/app-service/overview-managed-identity).
- [App Service main-container terminal/exec, prerequisites and Kudu distinction](https://learn.microsoft.com/en-us/azure/app-service/configure-linux-open-ssh-session).
- [Resource access-token version](https://learn.microsoft.com/en-us/entra/identity-platform/reference-app-manifest#requestedaccesstokenversion-attribute).
- [App-only tokens and assignment-required](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-client-creds-grant-flow#controlling-tokens-without-the-roles-claim).
- [Managed-identity app-role assignment](https://learn.microsoft.com/en-us/entra/identity/managed-identities-azure-resources/assign-app-role-managed-identity-powershell).
- [Graph resource-side app-role assignment API and permissions](https://learn.microsoft.com/en-us/graph/api/serviceprincipal-post-approleassignedto?view=graph-rest-1.0).
- [Graph application creation](https://learn.microsoft.com/en-us/graph/api/application-post-applications?view=graph-rest-1.0), [application update](https://learn.microsoft.com/en-us/graph/api/application-update?view=graph-rest-1.0), [service-principal creation](https://learn.microsoft.com/en-us/graph/api/serviceprincipal-post-serviceprincipals?view=graph-rest-1.0), and [service-principal update](https://learn.microsoft.com/en-us/graph/api/serviceprincipal-update?view=graph-rest-1.0).
- [Kudu's existing RBAC permission requirement](https://learn.microsoft.com/en-us/azure/app-service/resources-kudu#rbac-permissions-required-to-access-kudu).
- [AWS OIDC claim-key mapping](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_policies_iam-condition-keys.html#condition-keys-wif).
