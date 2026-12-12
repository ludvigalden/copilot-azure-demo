# A monthly cost budget on the resource group this root applies to, so
# production and staging each get their own. It changes nothing in Azure's
# behaviour: it mails the group's owners when the month's actual spend
# passes half and all of the amount, and when the forecast passes all of
# it, so an unexpected charge is seen within days rather than on the
# invoice. The shared services (AI Search, AI Services, the Container Apps
# environment) live in the production group and count against its budget.
resource "azurerm_consumption_budget_resource_group" "app" {
  name              = "${var.prefix}-monthly"
  resource_group_id = data.azurerm_resource_group.app.id
  amount            = var.monthly_budget
  time_grain        = "Monthly"

  time_period {
    start_date = "2026-12-01T00:00:00Z"
  }

  notification {
    threshold      = 50
    threshold_type = "Actual"
    operator       = "GreaterThan"
    contact_roles  = ["Owner"]
    contact_emails = var.budget_contact_emails
  }

  notification {
    threshold      = 100
    threshold_type = "Actual"
    operator       = "GreaterThan"
    contact_roles  = ["Owner"]
    contact_emails = var.budget_contact_emails
  }

  notification {
    threshold      = 100
    threshold_type = "Forecasted"
    operator       = "GreaterThan"
    contact_roles  = ["Owner"]
    contact_emails = var.budget_contact_emails
  }
}
