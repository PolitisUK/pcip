# Runtime dependency security remediation

29 November 2026. Separate dependency-only change from main; no application or workflow behaviour changes.

| Package | Existing | Selected fix | Reported findings |
| --- | --- | --- | --- |
| authlib | 1.7.2 | 1.9.1 | 9 |
| opentelemetry-api | 1.43.0 | 1.45.2 | 2 |
| certifi | 2026.7.22 | 2026.10.18 | 2 |
| dnspython | 2.8.0 | 2.9.2 | 2 |
| joserfc | 1.7.4 | 1.7.6 | 2 |
| oauthlib | 4.0.0 | 4.0.1 | 1 |

The scanner reports 18 entries across six packages, representing 17 distinct advisory IDs; certifi contains the same PYSEC advisory twice. No advisory is ignored or suppressed. Selected versions are the lowest fixes covering every reported finding in each of these packages. No major-version upgrade is required.

OpenTelemetry API 1.45.2 requires its compatible SDK/semantic-conventions family. The previous Azure Monitor 1.8.9 pins SDK ~1.43.0; 1.8.10 pins ~1.44.0. Azure Monitor 1.8.11 is the first compatible release accepting SDK ~1.45.0. SDK 1.45.2 pins semantic conventions 0.66b2, so instrumentation packages must also use 0.66b2. Azure Monitor 1.8.11 additionally requires its 1.0.0b58 exporter, Azure resource detector >=0.3.0, and HTTPX instrumentation. These coordinated dependency changes satisfy declared vendor constraints; the application code and telemetry configuration are unchanged.

Unrelated runtime pins are retained. requirements.txt direct pins/security floor and the full runtime lock agree. Full backend, PostgreSQL upgrade/drift/regression, dependency consistency, vulnerability, Bandit and Docker build/health checks must pass; exact final evidence is recorded in the PR. No deployed image or cloud setting changes as part of this PR.

## Advisory inventory

- authlib: PYSEC-2026-4357, PYSEC-2026-4359, PYSEC-2026-4358, PYSEC-2026-4355, PYSEC-2026-4360, PYSEC-2026-4356, PYSEC-2026-4354, CVE-2026-96760, CVE-2026-116672
- opentelemetry-api: CVE-2026-114603, CVE-2026-126360
- certifi: PYSEC-2026-4320
- dnspython: CVE-2026-114605, CVE-2026-128089
- joserfc: CVE-2026-119283, CVE-2026-119284
- oauthlib: CVE-2026-49272

Sources: pip-audit result for unchanged main lock; PyPI vendor dependency metadata for azure-monitor-opentelemetry 1.8.9/1.8.10/1.8.11 and installed locked package metadata.

https://pypi.org/project/azure-monitor-opentelemetry/1.8.11/
https://pypi.org/project/Authlib/1.9.1/
https://pypi.org/project/opentelemetry-api/1.45.2/
