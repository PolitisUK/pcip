# Bedrock inference cost model

Verified public regional price catalogue: 29 November 2026, source region Europe (London), `eu-west-2`. Exact service, SKU, rate dimension, unit, publication date, source URL and SHA-256 are in `pricing_evidence.json`. Catalogue prices are USD list prices, not invoice quotes or proof of model/region eligibility. No paid call was made.

## On-demand, standard, uncached text rates

| Model | Input USD / 1m tokens | Output USD / 1m tokens | Integration qualification |
| --- | ---: | ---: | --- |
| Claude Sonnet 4.6 | 3.30 | 16.50 | Regional geographic-profile rates; first evaluation candidate, not UK-only guarantee |
| Claude Sonnet 5.5 | 2.20 | 11.00 | Standard regional dimension; current runtime CountTokens incompatibility blocks use |
| Nova Pro | 1.13 | 4.52 | London on-demand dimensions; CountTokens compatibility unresolved |
| Nova Lite | 0.084 | 0.336 | London on-demand dimensions; low-cost comparison only, not quality or privacy approval |

The AmazonBedrockFoundationModels catalogue expresses Claude prices per **1M tokens**; AmazonBedrock expresses these Nova dimensions per **1K tokens**, converted by ×1,000. Global, batch, priority, flex and cache dimensions were excluded. Sonnet 5.5's lower rate does not make it eligible for this implementation. Inspect the actual account agreement/model/routing before adopting any row. Optional tools, extended-context surcharges, caching, special programmes or other tiers are not included or enabled.

Sources:
- https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonBedrockFoundationModels/current/eu-west-2/index.json
- https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonBedrock/current/eu-west-2/index.json
- https://aws.amazon.com/bedrock/pricing/

## Workload assumptions and forecasts

Each analytical request: **8,000 input tokens including instructions/context and 1,000 output tokens**. This is a planning assumption, not measured use. Development/testing: 200 requests/month. Pilot/customer: 1,000 requests/month (roughly five researchers × ten questions/day × twenty working days). Multiple customers scale this assumption linearly. The application's source cap and CountTokens gate can make a particular workload smaller or refuse it.

| Monthly scenario | Requests | Sonnet 4.6 | Sonnet 5.5* | Nova Pro* | Nova Lite* |
| --- | ---: | ---: | ---: | ---: | ---: |
| Development/testing | 200 | $8.58 | $5.72 | $2.71 | $0.20 |
| One council pilot | 1,000 | $42.90 | $28.60 | $13.56 | $1.01 |
| Five active councils | 5,000 | $214.50 | $143.00 | $67.80 | $5.04 |
| Twenty active councils | 20,000 | $858.00 | $572.00 | $271.20 | $20.16 |
| Fifty active councils | 50,000 | $2,145.00 | $1,430.00 | $678.00 | $50.40 |

*Comparative price arithmetic only: not approved/compatible model recommendations.* Formula: requests × (input tokens × input USD/million + output tokens × output USD/million) / 1,000,000. Figures are rounded to cents. A 10% retry/overhead sensitivity would raise the Sonnet 4.6 pilot inference estimate to $47.19; actual retry billing can differ. Doubling both token counts doubles this component, subject to configured hard token limits.

A real $2 fictional comparison of three tasks on one model should normally be far below the monthly development forecast, but the application reserves the worst permitted request/attempt amount and will block rather than overrun the approved cap. No guarantee of the actual comparison's cost is made before measured token counts and current agreed rates.

## What these forecasts exclude

Existing Azure compute/PostgreSQL/Blob/Key Vault/Service Bus/ACR/telemetry costs, TLS egress, paid CloudTrail/log destinations, taxes/VAT, foreign-exchange fees, developer time, support, separate transcription/OCR/embedding services and any requests outside the application. No dedicated GPU, provisioned throughput, Knowledge Base, vector service or persistent agent is commissioned.

Application caps are USD micro-unit estimates with expiring approved rates. Organisation and study ceilings are independently enforced by atomic reservations. Budgets cannot prevent an AWS administrator or another client from spending outside Citizen Centric. Review the aggregate customer allowance portfolio; AWS billing notifications are useful but are not hard caps. The initial UI supports up to $1,000 per monthly allowance; a larger legitimate requirement needs a separately reviewed limit change, not a bypass.

Renew the manifest at least monthly (and immediately on model/price/routing change), compare metadata estimates to billing and adjust commercial allowances using measured workloads. Do not claim that a last month's rate or arbitrary currency conversion is a current contractual cost.
