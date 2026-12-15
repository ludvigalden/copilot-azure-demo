# The authority reader role

The release's approval capture inventories who holds access to the
application before production is approved: role, deny and PIM
assignments, role definitions and delegations at every scope from the
tenant root management group down to the resources. The deployment
identity holds roles on its resource groups only, so it cannot see the
scopes above them, and the capture refuses with
`AUTHORITY_ANCESTRY_UNOBSERVABLE`.

`infra/terraform/bootstrap` declares a custom read-only role for those
reads, `<prefix>-authority-reader`, assigned to the deployment identity
at the tenant root management group. It is off by default
(`authority_reader = false`) and is applied once, by hand, on the
owner's decision.

## What the role allows

| Action | The capture's read |
| --- | --- |
| `Microsoft.Management/getEntities/action` | the subscription's management-group ancestry |
| `Microsoft.Management/managementGroups/read` | each management group in that ancestry |
| `Microsoft.Resources/subscriptions/read` | the subscription itself |
| `Microsoft.Authorization/roleAssignments/read` | role assignments at each scope |
| `Microsoft.Authorization/denyAssignments/read` | deny assignments at each scope |
| `Microsoft.Authorization/roleDefinitions/read` | the definitions those assignments use |
| `Microsoft.Authorization/roleAssignmentScheduleInstances/read` | active PIM assignments at each scope |
| `Microsoft.Authorization/roleEligibilityScheduleInstances/read` | eligible PIM assignments at each scope |
| `Microsoft.ManagedServices/registrationAssignments/read` | Lighthouse delegations on the subscription |

No resource reads, no writes and no data actions. Because it is
assigned at the tenant root, the identity can list these records for
every subscription and resource group in the tenant, whose scopes name
those resources; it cannot read the resources themselves.

## Applying it

Only someone with Owner or User Access Administrator at the tenant root
can create the role and assign it there. By default nobody has access
at the root; a Global Administrator gets it by elevating, which assigns
them User Access Administrator at scope `/`. Run this as the owner who
applied the bootstrap root (the state container grants the applying
user its blob role; anyone else's plan shows that grant changing, and
the guard below stops on it), from the repository root, with the
production name prefix in `PREFIX`:

```bash
az rest --method post --url "/providers/Microsoft.Authorization/elevateAccess?api-version=2016-07-01"
```

Sign out and in again so the new access is in your token, then plan,
guard and apply:

```bash
terraform -chdir=infra/terraform/bootstrap init -backend-config="resource_group_name=$PREFIX-tfstate" -backend-config="storage_account_name=$(printf %s "$PREFIX" | tr -d -)tfstate"
terraform -chdir=infra/terraform/bootstrap plan -var "prefix=$PREFIX" -var github_repository=ludvigalden/copilot-azure-demo -var authority_reader=true -out tfplan
terraform -chdir=infra/terraform/bootstrap show -json tfplan > authority-plan.json
python3 scripts/plan-guard.py authority-plan.json --require-state --expected "create azurerm_role_definition.cd_authority_reader[0]; create azurerm_role_assignment.cd_authority_reader[0]"
terraform -chdir=infra/terraform/bootstrap apply tfplan
```

The guard passes only a plan whose risky changes are exactly the role
and its assignment; anything else (a deletion, another grant, a
changed credential) stops it before the apply.

## Undoing the elevation

Remove the elevation as soon as the apply is done, as the same user:

```bash
az role assignment delete --assignee "$(az ad signed-in-user show --query id -o tsv)" --role "User Access Administrator" --scope "/"
```

Setting **Access management for Azure resources** back to **No** under
Microsoft Entra ID, Properties, does the same. The capture checks it:
an assignment left at `/` sits outside the scope chain it inventories
and refuses the capture with `AUTHORITY_SCOPE_BINDING`, so a forgotten
elevation stops the next release rather than going unseen.

## Checking it

Start the capture probe (`capture-probe.yml`, read-only). With the role
in place it gets past the ancestry, and the role and its assignment
appear in the capture's inventory like any other access above the
application.

To withdraw the role, apply the bootstrap root again with
`authority_reader=false` (the same elevation is needed to delete it).
