#!/usr/bin/env bash
# Applies the bootstrap root's authority reader role (a custom read-only
# role at the tenant root management group, assigned to the deployment
# identity) from Azure Cloud Shell, as the owner who applied bootstrap and
# who is a Global Administrator. It runs from a checkout pinned to one
# commit and does, in order, each step stopping the script on an error:
#
#   1. checks the checkout is the commit named, clean, and the right
#      subscription;
#   2. elevates the signed-in Global Administrator to User Access
#      Administrator at "/" and waits until it takes effect;
#   3. plans bootstrap with every variable given, and refuses unless the
#      plan creates the role definition and its assignment and nothing
#      else, then runs scripts/plan-guard.py over it;
#   4. applies exactly that plan, then plans again and requires no changes;
#   5. removes the elevation, and checks that the signed-in user can no
#      longer read role assignments at "/".
#
# The elevation is removed on every exit, including a failure in any step
# above. Usage, from a fresh clone: bash scripts/apply-authority-reader.sh <commit>
set -Eeuo pipefail

PINNED="${1:?usage: apply-authority-reader.sh <full commit sha>}"
PREFIX=copaz
REPOSITORY=ludvigalden/copilot-azure-demo
STATE_RG="$PREFIX-tfstate"
STATE_ACCOUNT="${PREFIX}tfstate"
EXPECTED='create azurerm_role_definition.cd_authority_reader[0]; create azurerm_role_assignment.cd_authority_reader[0]'
ONLY_THESE='["azurerm_role_assignment.cd_authority_reader[0] create","azurerm_role_definition.cd_authority_reader[0] create"]'

say() { printf '\n== %s\n' "$*"; }
die() { printf 'STOPPED: %s\n' "$*" >&2; exit 1; }

cd "$(git rev-parse --show-toplevel)"
[[ "$PINNED" =~ ^[0-9a-f]{40}$ ]] || die "the commit must be a full 40-character sha"
[ "$(git rev-parse HEAD)" = "$PINNED" ] || die "the checkout is not at $PINNED"
[ -z "$(git status --porcelain)" ] || die "the checkout has local changes"
for tool in az terraform jq python3; do
  command -v "$tool" > /dev/null || die "$tool is not installed"
done

ME="$(az ad signed-in-user show --query id -o tsv)"
[ -n "$ME" ] || die "no signed-in user"
az group show --name "$STATE_RG" --output none \
  || die "the state resource group $STATE_RG is not in the current subscription: az account set --subscription <production>"
export ARM_SUBSCRIPTION_ID
ARM_SUBSCRIPTION_ID="$(az account show --query id -o tsv)"

elevation=none # none, attempted (the call may have taken effect), active
remove_elevation() {
  [ "$elevation" != none ] || return 0
  say "Removing the elevated access at /"
  local attempt
  for attempt in 1 2 3 4 5; do
    if az role assignment delete --assignee "$ME" --role "User Access Administrator" --scope "/"; then
      elevation=none
      return 0
    fi
    sleep 10
  done
  if [ "$elevation" = attempted ]; then
    echo "No elevated access was found to remove." >&2
    elevation=none
    return 0
  fi
  echo "THE ELEVATION IS STILL IN PLACE. Remove it now:" >&2
  echo "  az role assignment delete --assignee $ME --role 'User Access Administrator' --scope /" >&2
  echo "or set 'Access management for Azure resources' to No in Microsoft Entra ID, Properties." >&2
  return 1
}
trap 'status=$?; remove_elevation || status=1; exit "$status"' EXIT

say "Elevating $ME to User Access Administrator at /"
elevation=attempted
az rest --method post --url "/providers/Microsoft.Authorization/elevateAccess?api-version=2016-07-01" --output none
elevation=active
for attempt in $(seq 1 30); do
  seen="$(az role assignment list --scope "/" --assignee "$ME" --role "User Access Administrator" \
    --query "[?scope=='/'] | length(@)" -o tsv 2> /dev/null || true)"
  [ "$seen" = 1 ] && break
  [ "$attempt" -lt 30 ] || die "the elevation did not take effect within five minutes; sign out and in again, then rerun"
  sleep 10
done

cd infra/terraform/bootstrap
say "Initialising against the bootstrap state"
terraform init -input=false -reconfigure \
  -backend-config="resource_group_name=$STATE_RG" \
  -backend-config="storage_account_name=$STATE_ACCOUNT" > /dev/null

# The state container's owner grant follows whoever applies; pass the one
# recorded in state so the plan does not move it.
OWNER="$(terraform show -json | jq -er '[.values.root_module.resources[]?
  | select(.address == "azurerm_role_assignment.owner_state_blob")
  | .values.principal_id][0]')"
VARS=(-var "prefix=$PREFIX" -var "github_repository=$REPOSITORY"
  -var "owner_principal_object_id=$OWNER" -var "authority_reader=true")

say "Planning"
terraform plan -input=false -out=tfplan "${VARS[@]}"
terraform show -json tfplan > plan.json
jq -e --argjson only "$ONLY_THESE" '[.resource_changes[]
  | select((.change.actions | inside(["no-op", "read"])) | not)
  | .address + " " + (.change.actions | join(","))] | sort == $only' plan.json > /dev/null \
  || die "the plan changes something other than creating the role and its assignment"
python3 ../../../scripts/plan-guard.py plan.json --label bootstrap --require-state --expected "$EXPECTED" \
  || die "the plan guard stopped the plan"

say "Applying exactly that plan"
terraform apply -input=false tfplan

say "Planning again: nothing may be left to change"
terraform plan -input=false -detailed-exitcode "${VARS[@]}" \
  || die "bootstrap still differs from its state after the apply"

remove_elevation

say "Checking the elevation is gone: reading role assignments at / must now be refused"
for attempt in $(seq 1 40); do
  if az role assignment list --scope "/" --assignee "$ME" --output none 2> /tmp/authority-reader-check.err; then
    [ "$attempt" -lt 40 ] || die "role assignments at / are still readable by $ME after the removal"
    sleep 15
  elif grep -qiE "AuthorizationFailed|does not have authorization" /tmp/authority-reader-check.err; then
    echo "Refused, as it should be: $ME holds no access at /."
    break
  else
    cat /tmp/authority-reader-check.err >&2
    die "the check failed for another reason"
  fi
done
say "Done: the authority reader role exists and the elevation is removed."
