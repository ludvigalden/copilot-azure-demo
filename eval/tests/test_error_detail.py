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
