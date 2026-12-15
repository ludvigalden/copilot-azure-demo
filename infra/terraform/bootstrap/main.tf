# One-time bootstrap: the Terraform state account and the CD identity that
# GitHub Actions assumes over OpenID Connect. Applied locally by the
# repository owner, then migrated to its own remote state.

terraform {
  required_version = ">= 1.9"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 5.7"
    }
    azuread = {
      source  = "hashicorp/azuread"
      version = "~> 3.10"
    }
    azapi = {
      source  = "Azure/azapi"
      version = "~> 2.13"
    }
  }

  # Migrated to remote state after the first local apply. The state resource
  # group and account names are passed on the command line with
  # -backend-config, so the same file drives local and workflow runs.
  backend "azurerm" {
    use_azuread_auth = true
    container_name   = "tfstate"
    key              = "bootstrap.tfstate"
  }
}

provider "azurerm" {
  features {}

  resource_providers_to_register = [
    "Microsoft.App",
    "Microsoft.CognitiveServices",
    "Microsoft.Search",
    "Microsoft.Storage",
    "Microsoft.ManagedIdentity",
  ]
}

locals {
  location      = "swedencentral"
  state_account = "${replace(var.prefix, "-", "")}tfstate"
}

data "azuread_client_config" "current" {}

data "azurerm_client_config" "current" {}

data "azuread_service_principal" "graph" {
  client_id = "00000003-0000-0000-c000-000000000000" # Microsoft Graph
}

# Dynamics CRM has no service principal in a fresh tenant; adopt it if one
# exists and create it otherwise, so the CD identity can hold the delegated
# user_impersonation grant that solution imports need.
resource "azuread_service_principal" "dynamics_crm" {
  client_id    = "00000007-0000-0000-c000-000000000000" # Dynamics CRM
  use_existing = true
}

resource "azurerm_resource_group" "state" {
  name     = "${var.prefix}-tfstate"
  location = local.location
}

# The application resource group is created here so the CD identity's grants
# can be scoped to it; the main root adopts it by data source and owns
# everything inside it.
resource "azurerm_resource_group" "app" {
  name     = "${var.prefix}-rg"
  location = local.location
}

resource "azurerm_storage_account" "state" {
  name                            = local.state_account
  resource_group_name             = azurerm_resource_group.state.name
  location                        = azurerm_resource_group.state.location
  account_kind                    = "StorageV2"
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  min_tls_version                 = "TLS1_2"
  shared_access_key_enabled       = false
  allow_nested_items_to_be_public = false
}

# Created through the management API because the account rejects shared-key
# access, which is what the data-plane container resource would need.
resource "azapi_resource" "state_container" {
  type      = "Microsoft.Storage/storageAccounts/blobServices/containers@2024-01-01"
  name      = "tfstate"
  parent_id = "${azurerm_storage_account.state.id}/blobServices/default"
}

resource "azuread_application" "cd" {
  display_name     = "${var.prefix}-cd"
  sign_in_audience = "AzureADMyOrg"
}

resource "azuread_service_principal" "cd" {
  client_id       = azuread_application.cd.client_id
  account_enabled = true
}

resource "azuread_application_federated_identity_credential" "cd" {
  application_id = azuread_application.cd.id
  display_name   = "github-actions-demo"
  description    = "GitHub Actions deploys from the demo environment of ${var.github_repository}."
  audiences      = ["api://AzureADTokenExchange"]
  issuer         = "https://token.actions.githubusercontent.com"
  subject        = "repo:${var.github_repository}:environment:demo"
}

# GitHub's environment-scoped OIDC subjects also carry the immutable owner
# and repository IDs alongside the names; both forms are trusted.
resource "azuread_application_federated_identity_credential" "cd_ids" {
  application_id = azuread_application.cd.id
  display_name   = "github-actions-demo-ids"
  description    = "The numeric subject form GitHub puts on environment-scoped tokens for ${var.github_repository}."
  audiences      = ["api://AzureADTokenExchange"]
  issuer         = "https://token.actions.githubusercontent.com"
  subject        = "repo:ludvigalden@30798446/copilot-azure-demo@1399509581:environment:demo"
}

resource "azurerm_role_assignment" "cd_contributor" {
  scope                = azurerm_resource_group.app.id
  role_definition_name = "Contributor"
  principal_id         = azuread_service_principal.cd.object_id
}

# Lets the CD identity create and change role assignments on the resources
# inside the application resource group, which the main root does.
resource "azurerm_role_assignment" "cd_rbac_admin" {
  scope                = azurerm_resource_group.app.id
  role_definition_name = "Role Based Access Control Administrator"
  principal_id         = azuread_service_principal.cd.object_id
}

resource "azurerm_role_assignment" "cd_state_blob" {
  scope                = "${azurerm_storage_account.state.id}/blobServices/default/containers/tfstate"
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = azuread_service_principal.cd.object_id
}

# The owner applies and reads Terraform state locally. The principal is
# whoever applies, unless owner_principal_object_id names it: the drift
# workflow plans as the CD identity and passes the recorded owner, so
# its plan does not show this grant moving to the CD identity.
resource "azurerm_role_assignment" "owner_state_blob" {
  scope                = "${azurerm_storage_account.state.id}/blobServices/default/containers/tfstate"
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = coalesce(var.owner_principal_object_id, data.azuread_client_config.current.object_id)
}

# Lets the CD identity manage the app registrations and service principals
# that the main root creates; ownership-based, so it grants nothing beyond
# the applications this pipeline creates itself.
resource "azuread_app_role_assignment" "cd_graph_owned_apps" {
  app_role_id         = data.azuread_service_principal.graph.app_role_ids["Application.ReadWrite.OwnedBy"]
  principal_object_id = azuread_service_principal.cd.object_id
  resource_object_id  = data.azuread_service_principal.graph.object_id
}

# The release's approval capture reads the API application's directory
# state before production is approved: its delegated permission grants, the
# app role assignments to its service principal, and the groups among the
# principals that hold access. Read-only roles, so the capture can observe
# what it compares and nothing more.
resource "azuread_app_role_assignment" "cd_graph_capture_reads" {
  for_each = toset([
    "Application.Read.All",
    "DelegatedPermissionGrant.Read.All",
    "GroupMember.Read.All",
  ])
  app_role_id         = data.azuread_service_principal.graph.app_role_ids[each.value]
  principal_object_id = azuread_service_principal.cd.object_id
  resource_object_id  = data.azuread_service_principal.graph.object_id
}

# The API application this pipeline creates does not list its creator as an
# owner, and the CD identity manages only what it owns — so the shared run
# could not attach its managed identity's federated credential to it. The
# ownership record closes that gap, applied once from the bootstrap root.
data "azuread_application" "api" {
  display_name = "${var.prefix}-api"
}

resource "azuread_application_owner" "cd_api" {
  application_id  = data.azuread_application.api.id
  owner_object_id = azuread_service_principal.cd.object_id
}

resource "azuread_service_principal_delegated_permission_grant" "cd_dynamics_crm" {
  claim_values                         = ["user_impersonation"]
  service_principal_object_id          = azuread_service_principal.cd.object_id
  resource_service_principal_object_id = azuread_service_principal.dynamics_crm.object_id
}

# The staging environment: its own resource group so its duplicated
# resources (container app, identity, tickets account, bot) live apart
# from production's while consuming the shared services, and the same CD
# grant pair scoped to it. The staging apply is gated on this existing.
resource "azurerm_resource_group" "staging" {
  name     = "${var.prefix}-staging-rg"
  location = local.location
}

resource "azurerm_role_assignment" "cd_contributor_staging" {
  scope                = azurerm_resource_group.staging.id
  role_definition_name = "Contributor"
  principal_id         = azuread_service_principal.cd.object_id
}

resource "azurerm_role_assignment" "cd_rbac_admin_staging" {
  scope                = azurerm_resource_group.staging.id
  role_definition_name = "Role Based Access Control Administrator"
  principal_id         = azuread_service_principal.cd.object_id
}

# GitHub's environment-scoped OIDC subjects for the staging environment,
# mirroring the demo pair: the name form and the immutable owner/repository
# id form GitHub puts on environment tokens.
resource "azuread_application_federated_identity_credential" "cd_staging" {
  application_id = azuread_application.cd.id
  display_name   = "github-actions-staging"
  description    = "GitHub Actions deploys from the staging environment of ${var.github_repository}."
  audiences      = ["api://AzureADTokenExchange"]
  issuer         = "https://token.actions.githubusercontent.com"
  subject        = "repo:${var.github_repository}:environment:staging"
}

resource "azuread_application_federated_identity_credential" "cd_staging_ids" {
  application_id = azuread_application.cd.id
  display_name   = "github-actions-staging-ids"
  description    = "The numeric subject form GitHub puts on environment-scoped tokens for ${var.github_repository}."
  audiences      = ["api://AzureADTokenExchange"]
  issuer         = "https://token.actions.githubusercontent.com"
  subject        = "repo:ludvigalden@30798446/copilot-azure-demo@1399509581:environment:staging"
}

# The release's approval capture inventories who holds access at every
# scope above the application: the management groups up to the tenant root
# and the subscription. These are the reads it makes there, and nothing
# else: no resource reads, no writes, no data actions. Assigned at the
# tenant root so the subscription's whole ancestry is visible; it lets the
# CD identity list role, deny and PIM assignments and role definitions
# everywhere below the root, but read no resource itself.
#
# Applying it needs Owner or User Access Administrator at the tenant root
# (a Global Administrator's elevated access, removed again afterwards):
# scripts/apply-authority-reader.sh does it, pinned to one commit, and
# docs/authority-reader.md explains it.
locals {
  tenant_root_group = "/providers/Microsoft.Management/managementGroups/${data.azurerm_client_config.current.tenant_id}"
}

resource "azurerm_role_definition" "cd_authority_reader" {
  count       = var.authority_reader ? 1 : 0
  name        = "${var.prefix}-authority-reader"
  scope       = local.tenant_root_group
  description = "Reads who holds access above the ${var.prefix} resource groups, for the release's approval capture. Read-only."

  permissions {
    actions = [
      "Microsoft.Management/getEntities/action",
      "Microsoft.Management/managementGroups/read",
      "Microsoft.Resources/subscriptions/read",
      "Microsoft.Authorization/roleAssignments/read",
      "Microsoft.Authorization/denyAssignments/read",
      "Microsoft.Authorization/roleDefinitions/read",
      "Microsoft.Authorization/roleAssignmentScheduleInstances/read",
      "Microsoft.Authorization/roleEligibilityScheduleInstances/read",
      "Microsoft.ManagedServices/registrationAssignments/read",
    ]
  }

  assignable_scopes = [local.tenant_root_group]
}

resource "azurerm_role_assignment" "cd_authority_reader" {
  count              = var.authority_reader ? 1 : 0
  scope              = local.tenant_root_group
  role_definition_id = azurerm_role_definition.cd_authority_reader[0].role_definition_resource_id
  principal_id       = azuread_service_principal.cd.object_id
  principal_type     = "ServicePrincipal"
}
