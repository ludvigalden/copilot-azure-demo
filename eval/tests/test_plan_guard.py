"""The production plan guard and the one definition of Terraform inputs."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses resolve their module by name
    spec.loader.exec_module(module)
    return module


guard = load("plan_guard", "scripts/plan-guard.py")
inputs = load("terraform_inputs", "scripts/terraform-inputs.py")

STATE = {"values": {"root_module": {"resources": [{"address": "x.y"}]}}}


def change(address, actions, before=None, after=None, **extra):
    kind = address.split(".")[0]
    body = {"actions": actions, "before": before, "after": after}
    body.setdefault("after_unknown", {})
    body.update(extra)
    return {"address": address, "type": kind, "change": body}


def plan(*changes, outputs=None, state=STATE):
    return {
        "resource_changes": list(changes),
        "output_changes": outputs or {},
        "prior_state": state,
    }


def stops(document, expected="", require_state=True):
    verdict = guard.judge(document, guard.parse_expected(expected), require_state)
    return verdict["stops"], verdict


def test_an_empty_plan_passes_with_no_changes():
    found, verdict = stops(plan(change("azurerm_container_app.app", ["no-op"])))
    assert found == [] and verdict["has_changes"] is False


def test_a_plain_update_passes():
    found, verdict = stops(
        plan(
            change(
                "azurerm_cognitive_deployment.chat",
                ["update"],
                {"sku": [{"capacity": 1}]},
                {"sku": [{"capacity": 20}]},
            )
        )
    )
    assert found == [] and verdict["has_changes"] is True


@pytest.mark.parametrize(
    "address,actions,reason",
    [
        ("azurerm_storage_account.tickets", ["delete"], "deletion"),
        ("azurerm_storage_account.tickets", ["delete", "create"], "replacement"),
        ("azurerm_storage_account.tickets", ["create", "delete"], "replacement"),
        ("azurerm_storage_account.tickets", ["forget"], "deletion"),
        ("azurerm_role_assignment.openai_user_app", ["create"], "access"),
        ("azuread_app_role_assignment.cd_graph", ["create"], "access"),
        ("azurerm_role_definition.cd_authority_reader[0]", ["update"], "access"),
        (
            "azuread_application_federated_identity_credential.api_managed_identity[0]",
            ["create"],
            "access",
        ),
    ],
)
def test_deletions_replacements_and_access_stop(address, actions, reason):
    found, _ = stops(plan(change(address, actions, {"a": 1}, {"a": 2})))
    assert len(found) == 1 and reason in found[0]


def test_redirect_address_changes_stop_even_on_another_type():
    before = {
        "single_page_application": [{"redirect_uris": ["https://a/", "https://s/"]}]
    }
    after = {"single_page_application": [{"redirect_uris": ["https://a/"]}]}
    found, _ = stops(
        plan(change("azuread_application.api[0]", ["update"], before, after))
    )
    assert len(found) == 1
    assert "redirect addresses" in found[0] and "identity" in found[0]


def test_an_identity_block_change_stops():
    before = {"identity": [{"type": "UserAssigned", "identity_ids": ["a"]}], "x": 1}
    after = {"identity": [{"type": "UserAssigned", "identity_ids": ["b"]}], "x": 1}
    found, _ = stops(
        plan(change("azurerm_container_app.app", ["update"], before, after))
    )
    assert len(found) == 1 and "identity" in found[0]


def test_a_sensitive_attribute_change_stops():
    found, _ = stops(
        plan(
            change(
                "azurerm_container_app.app",
                ["update"],
                {"secret": [{"name": "k", "value": "old"}], "tags": {}},
                {"secret": [{"name": "k", "value": "new"}], "tags": {}},
                before_sensitive={"secret": True},
                after_sensitive={"secret": True},
            )
        )
    )
    assert len(found) == 1 and "secret" in found[0]


def test_an_unchanged_sensitive_attribute_does_not_stop():
    found, _ = stops(
        plan(
            change(
                "azurerm_container_app.app",
                ["update"],
                {"secret": [{"value": "same"}], "tags": {"a": "1"}},
                {"secret": [{"value": "same"}], "tags": {"a": "2"}},
                before_sensitive={"secret": True},
                after_sensitive={"secret": True},
            )
        )
    )
    assert found == []


def test_an_unknown_after_value_counts_as_changed():
    found, _ = stops(
        plan(
            change(
                "azuread_application.api[0]",
                ["update"],
                {"web": [{"redirect_uris": ["a"]}]},
                {"web": [{}]},
                after_unknown={"web": [{"redirect_uris": True}]},
            )
        )
    )
    assert len(found) == 1 and "redirect addresses" in found[0]


def test_named_expected_changes_pass_and_stale_ones_stop():
    document = plan(change("azurerm_role_assignment.a", ["create"], None, {"a": 1}))
    assert stops(document, "create azurerm_role_assignment.a")[0] == []
    found, _ = stops(document, "create azurerm_role_assignment.a; delete foo.bar")
    assert found == ["expected delete foo.bar is not a risky change in this plan"]
    found, _ = stops(document, "update azurerm_role_assignment.a")
    assert len(found) == 2


def test_an_expectation_must_name_an_action():
    with pytest.raises(ValueError):
        guard.parse_expected("azurerm_role_assignment.a")


def test_an_empty_prior_state_stops_when_state_is_required():
    document = plan(change("azurerm_resource_group.x", ["create"], None, {}), state={})
    assert any("prior state is empty" in s for s in stops(document)[0])
    assert stops(document, require_state=False)[0] == []


def test_output_only_changes_count_as_changes():
    _, verdict = stops(plan(outputs={"app_url": {"actions": ["update"]}}))
    assert verdict["has_changes"] is True and verdict["stops"] == []


def test_the_command_line_exit_codes(tmp_path, capsys):
    path = tmp_path / "plan.json"
    out = tmp_path / "out"
    path.write_text(
        json.dumps(plan(change("azurerm_role_assignment.a", ["delete"], {}, None)))
    )
    argv = sys.argv
    try:
        sys.argv = ["plan-guard", str(path), "--output", str(out)]
        assert guard.main() == 1
        sys.argv = [
            "plan-guard",
            str(path),
            "--expected",
            "delete azurerm_role_assignment.a",
            "--output",
            str(out),
        ]
        assert guard.main() == 0
        path.write_text("not json")
        sys.argv = ["plan-guard", str(path)]
        assert guard.main() == 2
    finally:
        sys.argv = argv
    assert out.read_text().splitlines()[-2:] == ["changes=true", "passed=true"]


# The inputs: one table for both planes.

STAGING = {
    "TFSTATE_RESOURCE_GROUP": "demo-tfstate",
    "TFSTATE_STORAGE_ACCOUNT": "demotfstate",
    "TFSTATE_KEY": "staging.tfstate",
    "NAME_PREFIX": "demo-staging",
    "SHARED_PREFIX": "demo",
    "INDEX_NAME": "kb-staging",
    "CD_PRINCIPAL_OBJECT_ID": "11111111-1111-1111-1111-111111111111",
    "ACT_PRINCIPAL_OBJECT_ID": "22222222-2222-2222-2222-222222222222",
}
PRODUCTION = {
    "PRODUCTION_NAME_PREFIX": "demo",
    "PRODUCTION_EXTRA_REDIRECT_URIS": '["https://demo-staging-app.example/"]',
    "PRODUCTION_OWNER_PRINCIPAL_OBJECT_ID": "33333333-3333-3333-3333-333333333333",
}
SECRETS = {"PRODUCTION_PUBLIC_HOSTNAME": "demo.example", "SHARED_AI_ACCOUNT_KEY": "k"}


def test_production_reads_its_prefixed_variables_and_fixes_the_owner_ones():
    resolved = inputs.resolve("production", STAGING | PRODUCTION, SECRETS)
    variables = resolved["variables"]
    assert variables["prefix"] == "demo"
    assert variables["shared_prefix"] == ""
    assert variables["act_principal_object_id"] == ""
    assert variables["shared_ai_account_key"] == ""
    assert variables["index_name"] == "kb"
    assert variables["public_hostname"] == "demo.example"
    assert (
        variables["extra_redirect_uris"] == PRODUCTION["PRODUCTION_EXTRA_REDIRECT_URIS"]
    )
    assert resolved["backend"] == {
        "TFSTATE_RESOURCE_GROUP": "demo-tfstate",
        "TFSTATE_STORAGE_ACCOUNT": "demotfstate",
        "TFSTATE_KEY": "main.tfstate",
    }


def test_staging_reads_its_own_variables():
    variables = inputs.resolve("staging", STAGING | PRODUCTION, SECRETS)["variables"]
    assert variables["prefix"] == "demo-staging"
    assert variables["shared_prefix"] == "demo"
    assert variables["public_hostname"] == ""
    assert variables["shared_ai_account_key"] == "k"
    assert variables["owner_principal_object_id"] == ""


@pytest.mark.parametrize(
    "plane,drop,message",
    [
        (
            "production",
            "PRODUCTION_EXTRA_REDIRECT_URIS",
            "PRODUCTION_EXTRA_REDIRECT_URIS",
        ),
        ("production", "PRODUCTION_PUBLIC_HOSTNAME", "PRODUCTION_PUBLIC_HOSTNAME"),
        ("production", "PRODUCTION_NAME_PREFIX", "PRODUCTION_NAME_PREFIX"),
        ("staging", "TFSTATE_KEY", "TFSTATE_KEY"),
        ("staging", "SHARED_PREFIX", "SHARED_PREFIX"),
        ("staging", "CD_PRINCIPAL_OBJECT_ID", "CD_PRINCIPAL_OBJECT_ID"),
    ],
)
def test_a_missing_required_input_refuses_the_plane(plane, drop, message):
    variables = {k: v for k, v in (STAGING | PRODUCTION).items() if k != drop}
    secrets = {k: v for k, v in SECRETS.items() if k != drop}
    with pytest.raises(inputs.InputError, match=message):
        inputs.resolve(plane, variables, secrets)


def test_an_empty_redirect_list_refuses_production():
    variables = STAGING | PRODUCTION | {"PRODUCTION_EXTRA_REDIRECT_URIS": "[]"}
    with pytest.raises(inputs.InputError, match="at least one address"):
        inputs.resolve("production", variables, SECRETS)


def test_staging_on_production_state_key_is_refused():
    with pytest.raises(inputs.InputError, match="must differ"):
        inputs.resolve("staging", STAGING | {"TFSTATE_KEY": "main.tfstate"}, SECRETS)


def test_malformed_values_are_refused():
    with pytest.raises(inputs.InputError, match="object ID"):
        inputs.resolve("staging", STAGING | {"CD_PRINCIPAL_OBJECT_ID": "nope"}, SECRETS)
    bad = STAGING | PRODUCTION | {"PRODUCTION_EXTRA_REDIRECT_URIS": "https://a/"}
    with pytest.raises(inputs.InputError, match="JSON list"):
        inputs.resolve("production", bad, SECRETS)


def test_a_production_override_of_a_shared_value_wins():
    variables = (
        STAGING | PRODUCTION | {"PRODUCTION_TFSTATE_STORAGE_ACCOUNT": "prodstate"}
    )
    resolved = inputs.resolve("production", variables, SECRETS)
    assert resolved["backend"]["TFSTATE_STORAGE_ACCOUNT"] == "prodstate"


def test_gh_variable_list_output_is_read():
    listed = json.dumps([{"name": k, "value": v} for k, v in STAGING.items()])
    assert inputs.load_vars(listed) == STAGING


def test_the_summary_masks_secrets():
    resolved = inputs.resolve("production", STAGING | PRODUCTION, SECRETS)
    text = inputs.summary("production", resolved)
    assert "demo.example" not in text
    assert "| `TF_VAR_public_hostname` | `set` |" in text
    assert "| `TF_VAR_prefix` | `demo` |" in text


def test_every_main_root_variable_is_defined_once():
    """A variable the root declares and no plane passes would silently default."""
    declared = set()
    for path in (ROOT / "infra/terraform/main").glob("*.tf"):
        for line in path.read_text().splitlines():
            if line.startswith('variable "'):
                declared.add(line.split('"')[1])
    passed = {item.name for item in inputs.VARIABLES}
    # Left at their defaults on purpose: the search tier, the budget, and
    # ServiceNow, which no plane configures.
    left = {
        "search_sku",
        "monthly_budget",
        "budget_contact_emails",
        "servicenow_instance_url",
        "servicenow_username",
        "servicenow_password",
    }
    assert passed | left == declared
    assert not passed & left
