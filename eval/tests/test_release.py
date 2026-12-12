"""Hermetic prompt-hash precision and shared source-hash helper controls."""

import hashlib
import importlib.util
import re

import pytest

import gate
import produce
import release
from produce import ProduceError


def deployed_source() -> str:
    return (release.ROOT / release.ANSWER_PROMPT_SOURCE).read_text()


def runtime_prompt() -> str:
    """The string the API sends, imported rather than parsed."""
    path = release.ROOT / release.ANSWER_PROMPT_SOURCE
    spec = importlib.util.spec_from_file_location("deployed_prompts", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.ANSWER_PROMPT


def test_answer_prompt_extraction_reproduces_the_runtime_string():
    source = deployed_source()
    extracted = release.answer_prompt(source)
    assert extracted == runtime_prompt()
    assert (
        hashlib.sha256(extracted.encode()).hexdigest()
        != hashlib.sha256(source.encode()).hexdigest()
    )


def test_deployed_source_carries_the_answer_cap():
    assert re.search(
        rf"^{re.escape(release.ANSWER_CAP_LINE)}$", deployed_source(), re.MULTILINE
    )


def test_prompt_text_mutation_changes_the_hash():
    source = deployed_source().replace("four sentences", "five sentences")
    extracted = release.answer_prompt(source)
    assert extracted != runtime_prompt()
    assert (
        hashlib.sha256(extracted.encode()).hexdigest()
        != hashlib.sha256(runtime_prompt().encode()).hexdigest()
    )


def test_change_outside_the_prompt_keeps_the_hash():
    source = deployed_source().replace(
        "ANSWER_PROMPT = ", "# tuning note\nANSWER_PROMPT = ", 1
    )
    assert release.answer_prompt(source) == runtime_prompt()


def test_missing_answer_prompt_fails_closed():
    source = deployed_source().replace("ANSWER_PROMPT = ", "ANSWER_TEXT = ", 1)
    with pytest.raises(ProduceError, match="lacks the answer prompt"):
        release.answer_prompt(source)


def test_computed_answer_prompt_fails_closed():
    source = deployed_source().replace(
        'ANSWER_PROMPT = """', 'ANSWER_PROMPT = PREFIX + """', 1
    )
    with pytest.raises(ProduceError, match="lacks the answer prompt"):
        release.answer_prompt(source)
    formatted = deployed_source().replace("four sentences", "{limit} sentences", 1)
    with pytest.raises(ProduceError, match="plain literal"):
        release.answer_prompt(formatted)


def test_shared_source_hashes_match_the_producer_constants():
    assert release.authoritative_source_hashes() == {
        "dataset_sha256": hashlib.sha256(
            produce.DEFAULT_DATASET.read_bytes()
        ).hexdigest(),
        "judge_prompt_sha256": hashlib.sha256(
            produce.JUDGE_PROMPT_TEMPLATE.encode()
        ).hexdigest(),
    }


def test_verify_drift_rejections_use_the_shared_hashes():
    local = release.authoritative_source_hashes()
    with pytest.raises(ProduceError, match="dataset"):
        release.verify({}, dict(local, dataset_sha256="0" * 64))
    with pytest.raises(ProduceError, match="judge prompt"):
        release.verify({}, dict(local, judge_prompt_sha256="0" * 64))


def test_budgets_scale_with_the_golden_set():
    count = len(produce.load_dataset(produce.DEFAULT_DATASET))
    assert count == gate.GOLDEN_QUESTIONS
    assert gate.TOTAL_ATTEMPT_CAP == count * (
        gate.ANSWER_ATTEMPTS_PER_QUESTION + gate.JUDGE_ATTEMPTS_PER_QUESTION
    )
    assert gate.ANSWER_OUTPUT_TOKEN_CAP == (
        count * gate.ANSWER_ATTEMPTS_PER_QUESTION * gate.ANSWER_MAX_OUTPUT_TOKENS
    )
    assert gate.JUDGE_TOKEN_CAP == count * gate.JUDGE_TOKENS_PER_QUESTION
    assert gate.MAX_DURATION_SECONDS == (
        gate.RELEASE_DEADLINE_SECONDS - gate.DEADLINE_RESERVE_SECONDS
    )
    # ~120s a question was measured at capacity 1 (Actions run 37486347804).
    assert count * 120 <= gate.MAX_DURATION_SECONDS
    defaults = produce.RunConfig.__dataclass_fields__
    assert defaults["max_duration_seconds"].default == gate.MAX_DURATION_SECONDS
    budget = produce.Budget.__dataclass_fields__
    assert budget["total_attempt_cap"].default == gate.TOTAL_ATTEMPT_CAP
    assert budget["judge_token_cap"].default == gate.JUDGE_TOKEN_CAP
    assert budget["answer_output_token_cap"].default == gate.ANSWER_OUTPUT_TOKEN_CAP


def test_workflow_timeouts_cover_the_release_deadline():
    for name in ("release-candidate.yml", "ingest-candidate.yml"):
        workflow = (release.ROOT / ".github" / "workflows" / name).read_text()
        for minutes in re.findall(r"timeout-minutes: (\d+)", workflow):
            assert int(minutes) * 60 >= gate.RELEASE_DEADLINE_SECONDS + 300, name
