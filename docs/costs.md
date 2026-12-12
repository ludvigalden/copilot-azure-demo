# What the demo costs

Everything this repository's Terraform creates, what each part costs
while nobody uses the demo, and what the subscription's cost analysis
showed for 2026. The subscription bills in SEK; the Azure portal's cost
analysis is the authority.

## Measured, 2026

The production resource group cost 83.39 kr in 2026, of which 80.19 kr
was Dataverse (in December, all 17.56 kr of it). The staging group and
the Terraform state group cost under 0.20 kr together. Container Apps,
the models and AI Search cost close to nothing.

The Dataverse charge is not this Terraform's: it is the Power Platform
environment of the banked Copilot Studio path, added to a pay-as-you-go
billing policy that bills it to this subscription every day, used or
not (about 1.5 kr a day). The demo does not need it: the primary agent
runs in code and already serves Microsoft Teams through the Azure Bot
([ADR 0005](adr/0005-agent-in-code.md)). Either

- remove the environment from the billing policy and delete the policy
  and the environment, which ends the charge; the solution still packs
  on every pull request, and the import job skips while
  `POWER_PLATFORM_ENVIRONMENT_URL` is unset, or
- to keep the banked path importable, recreate the environment as a
  Developer environment, which is free and needs no billing policy
  ([the setup checklist](power-platform-setup.md), step 2), and point
  `POWER_PLATFORM_ENVIRONMENT_URL` at it.

## What each resource costs

| Resource | Tier | Idle | Used |
|---|---|---|---|
| Container app (production, staging) | Consumption, `min_replicas = 0`, 0.5 vCPU / 1 GiB | 0 | Billed per second while warm, after the subscription's monthly free grant (180,000 vCPU-seconds, 360,000 GiB-seconds) |
| Container Apps environment | Consumption workload profile only | 0 | — |
| Azure AI Search | Free (50 MB, three indexes), semantic ranker on its free plan | 0 | Free plan: 1,000 semantic queries a month |
| AI Services account, `gpt-4.1-mini` and `text-embedding-3-small` | S0, Standard and DataZoneStandard deployments (pay per token) | 0 | Öre per question; the release's evaluation and the weekly ingest add the same order |
| Storage accounts (tickets, production and staging; Terraform state) | Standard LRS | Öre | Öre |
| Azure Bot, Direct Line and Teams channels | F0 | 0 | Standard channels are free |
| Identities, role assignments, Entra applications | — | 0 | 0 |
| Budgets (`budget.tf`) | — | 0 | 0 |

The image lives in the GitHub Container Registry, free for a public
package; no Azure Container Registry is part of this demo.

## Where else a bill can come from

The places to look in the portal's cost analysis, grouped by resource
and by meter, when the figures above no longer hold:

- **A paid tier set by hand.** AI Search allows one free service per
  subscription; a second must be Basic. `terraform plan` shows drift on
  the search service's `sku` if it was changed outside Terraform.
- **Microsoft Defender for Cloud plans** on the subscription, such as
  Defender for Storage (billed per storage account).
- **A pay-as-you-go billing policy** for Power Platform, as above.
- **Resources created outside Terraform**: a Log Analytics workspace or
  Application Insights added from the portal, a Foundry hub or project
  (which brings its own storage account and key vault), or anything left
  from earlier experiments.
- **A container app kept warm.** Any request wakes a replica for five
  minutes (the default cooldown), so a monitor or crawler calling every
  few minutes keeps it at the active rate around the clock.

## Budgets

`budget.tf` puts a monthly budget on each resource group
(`monthly_budget`, default 30 kr) that mails the group's owners, and the
addresses in `budget_contact_emails`, at 50 % and 100 % of actual spend
and at 100 % of the forecast. A budget on the whole subscription, which
also covers resources outside these groups, is the subscription owner's
to set in the portal.
