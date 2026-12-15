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

# Grants the CD identity the custom read-only role at the tenant root
# management group that the release's approval capture needs (see
# main.tf). The owner decided on 2026-12-15 that it is wanted, so every
# plan includes it: once applied it is neither drift nor planned for
# deletion. false plans its removal, and only a tenant administrator with
# access at the root can apply either (docs/authority-reader.md).
variable "authority_reader" {
  type    = bool
  default = true
}
