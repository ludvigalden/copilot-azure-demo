# Name prefix; every Azure resource name derives from it. Globally unique
# per deployer, because storage account names and the AI services subdomain
# are global namespaces.
variable "prefix" {
  type = string
}

# GitHub repository (owner/name) that CD deploys from; it is the trust
# subject of the federated credential.
variable "github_repository" {
  type = string
}

# The owner who holds the state container's blob role; empty means the
# principal applying. Set only by a plan that runs as another identity.
variable "owner_principal_object_id" {
  type    = string
  default = null
}
