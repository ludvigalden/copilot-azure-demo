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
at the tenant root management group. The owner approved it on
2026-12-15 ("narrow read-only: yes"), so `authority_reader` defaults to
`true`: every bootstrap plan, including the daily `drift.yml` one,
includes the role. Until it is applied, the drift run reports bootstrap
as behind `main` and names the command; once it is applied, the role is
neither drift nor planned for deletion. Only `authority_reader = false`
plans its removal. It is applied once, by hand, by the owner.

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
them User Access Administrator at scope `/`.

`scripts/apply-authority-reader.sh` does the whole procedure from
Azure Cloud Shell, as the owner who applied bootstrap, from a checkout
pinned to one commit. Each step stops the script on an error, and the
elevation is removed on every exit, including a failure in a later step:

1. It checks the checkout is the commit named and clean, and that the
   subscription holds the state resource group.
2. It elevates the signed-in user and waits until the assignment at `/`
   shows.
3. It plans bootstrap with every variable given (`prefix`,
   `github_repository`, the owner recorded in state, `authority_reader`),
   refuses unless the plan creates exactly the role definition and its
   assignment, and runs `scripts/plan-guard.py` over it.
4. It applies exactly that plan, then plans again and requires no
   changes.
5. It removes the elevation, then checks, with a few retries, that the
   list of role assignments at `/` (inherited and group assignments
   included) holds none for the signed-in user. Azure still lets the user
   list there without a role, so the check reads the list and does not
   wait for a refusal.

The role definition and its assignment are the only changes. Any other
difference between bootstrap and its state stops the script before the
apply.

A later bootstrap apply by the owner reads the role at the tenant root
when it refreshes. Whether that read needs the elevation is not
verified; if the refresh is refused, elevate first, or plan with
`-refresh=false` as the drift run does.

## Checking it

Start the capture probe (`capture-probe.yml`, read-only). With the role
in place it gets past the ancestry, and the role and its assignment
appear in the capture's inventory like any other access above the
application.

To withdraw the role, apply the bootstrap root with
`authority_reader=false`, with the same elevation.
