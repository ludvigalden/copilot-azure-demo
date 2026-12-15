"""The shared capture targets and the capture probe's redacted output."""

from __future__ import annotations

import capture_targets
import dependency_baseline as b
import probe_capture

SUBSCRIPTION = "654085ac-1de7-4f78-9a90-473a05012c34"
ROOT = f"/subscriptions/{SUBSCRIPTION}/resourceGroups/"
ENV = {
    "TENANT": "2117ed34-480a-456c-82c8-1845bf21c3c5",
    "SUBSCRIPTION": SUBSCRIPTION,
    "STAGING_PREFIX": "copaz-staging",
    "PRODUCTION_PREFIX": "copaz",
    "SHARED_PREFIX": "copaz",
    "STAGING_TICKETS_RESOURCE_ID": ROOT
    + "copaz-staging-rg/providers/Microsoft.Storage/storageAccounts/copazstagingtickets",
    "PRODUCTION_TICKETS_RESOURCE_ID": ROOT
    + "copaz-rg/providers/Microsoft.Storage/storageAccounts/copaztickets",
    "STAGING_INDEX": "kb-staging",
    "STAGING_CHAT": "chat-staging",
    "STAGING_EMBEDDING": "embedding-staging",
    "PRODUCTION_INDEX": "kb",
    "PRODUCTION_CHAT": "chat",
    "PRODUCTION_EMBEDDING": "embedding",
}


def test_each_plane_gets_its_own_names_and_the_shared_owner():
    targets = capture_targets.targets_from_env(ENV)
    staging, production = targets["staging"], targets["production"]
    assert staging["app_resource_id"] == (
        ROOT
        + "copaz-staging-rg/providers/Microsoft.App/containerApps/copaz-staging-app"
    )
    assert production["app_resource_id"] == (
        ROOT + "copaz-rg/providers/Microsoft.App/containerApps/copaz-app"
    )
    # Staging consumes the shared owner's search service and AI account.
    for plane in (staging, production):
        assert plane["search_resource_id"] == (
            ROOT + "copaz-rg/providers/Microsoft.Search/searchServices/copaz-srch"
        )
        assert plane["ai_resource_id"] == (
            ROOT + "copaz-rg/providers/Microsoft.CognitiveServices/accounts/copaz-ai"
        )
        b.validate_target(plane)
    assert (staging["index_name"], staging["chat_deployment"]) == (
        "kb-staging",
        "chat-staging",
    )
    assert (production["index_name"], production["chat_deployment"]) == ("kb", "chat")


def test_probe_reports_each_plane_without_observed_values(monkeypatch, capsys):
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)

    def capture(self, target):
        if target["index_name"] == "kb":
            observed = {"secret": "secret-canary"}
            return observed["missing"]
        return {"plane": "staging"}

    monkeypatch.setattr(b.AzureCapture, "capture", capture)
    assert probe_capture.main([]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "capture probe: staging: captured"
    assert out[1] == "capture probe: production: failed KeyError"
    assert out[2].startswith("capture probe: production: raised at probe_capture.main:")
    assert "secret-canary" not in "\n".join(out)


def test_probe_reports_a_stable_rejection(monkeypatch, capsys):
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)

    def capture(self, target):
        raise b.BaselineError("MISSING_IDENTITY")

    monkeypatch.setattr(b.AzureCapture, "capture", capture)
    assert probe_capture.main([]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "capture probe: staging: rejected MISSING_IDENTITY"
    assert out[2] == "capture probe: production: rejected MISSING_IDENTITY"


def test_collecting_records_every_schema_mismatch_and_names_keys_only():
    import pytest

    import dependency_baseline as b

    with b.collecting() as found:
        b.exact({"a": "SECRET", "x": 1}, {"a", "b"})
        b.exact({"name": "v", "extra": 1}, {"name"})
        b.exact("SECRET", {"name"})
    assert [(r.get("unexpected"), r.get("missing")) for r in found] == [
        (["x"], ["b"]),
        (["extra"], []),
        (None, None),
    ]
    assert "SECRET" not in repr(found)
    with pytest.raises(b.BaselineError, match="^UNSUPPORTED_SCHEMA$"):
        b.exact({"x": 1}, {"a"})


def test_the_probe_reports_all_model_mismatches_of_a_candidate():
    import dependency_baseline as b
    import probe_capture

    models = [
        {"name": "m", "version": "1", "format": "OpenAI", "sku": "x"},
        {"name": "m", "version": "1"},
    ]
    with b.collecting() as found:
        for model in models:
            try:
                b.validate_model_name(model)
            except (b.BaselineError, KeyError):
                pass
    described = [probe_capture.describe(r) for r in found]
    assert "unexpected [sku]" in described[0]
    assert "missing [format]" in described[1]
