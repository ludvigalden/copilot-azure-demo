"""The baseline's HTTP failure detail names the ARM error code and scope kind."""

import io
import urllib.error

import dependency_baseline as b


def failure(body: bytes) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("u", 400, "bad", None, io.BytesIO(body))  # type: ignore[arg-type]


def test_the_error_code_is_kept_when_plain():
    assert (
        b.error_code(failure(b'{"error":{"code":"InvalidFilter"}}')) == "InvalidFilter"
    )


def test_anything_else_in_the_body_is_dropped():
    assert b.error_code(failure(b'{"error":{"code":"a b c 123 secret"}}')) == ""
    assert b.error_code(failure(b"not json")) == ""


def test_documented_metadata_is_ignored_where_it_carries_no_configuration():
    import authority_state as a

    principal = "11111111-1111-1111-1111-111111111111"
    a.deny_principals(
        [{"id": principal, "type": "User", "displayName": "x", "email": "y"}], {}
    )
    projected = b.model_projection(
        {
            "id": "/subscriptions/11111111-1111-1111-1111-111111111111/resourceGroups/rg/providers/Microsoft.CognitiveServices/accounts/a/deployments/d",
            "properties": {
                "model": {"name": "m", "version": "1", "format": "OpenAI"},
                "capacitySettings": {"designatedCapacity": 1},
            },
            "sku": {"name": "Standard", "capacity": 1},
        }
    )
    assert "capacitySettings" not in projected["properties"]
