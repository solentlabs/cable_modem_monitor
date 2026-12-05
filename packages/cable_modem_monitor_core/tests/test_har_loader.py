"""Tests for HAR loading and the HNAP merge.

Covers load_har_json() (LFS pointer detection, normal loading) and
merge_hnap_har_responses() (which entries are HNAP data, body decoding).
"""

from __future__ import annotations

import base64
import json
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from solentlabs.cable_modem_monitor_core.har import (
    LfsPointerError,
    get_soap_action,
    load_har_json,
    merge_hnap_har_responses,
)

_FIXTURE_DIR = Path(__file__).parent / "fixtures" / "har_loader"


def _fixture_text(name: str) -> str:
    """Read a har_loader fixture file as text."""
    return (_FIXTURE_DIR / name).read_text(encoding="utf-8").strip()


LFS_POINTER = (
    "version https://git-lfs.github.com/spec/v1\n"
    "oid sha256:4d7a214614ab2935c943f9e0ff69d22eadbb8f32b1258daaa5e2ca24d17e2393\n"
    "size 12345\n"
)

MINIMAL_HAR: dict[str, Any] = {"log": {"entries": []}}


class TestLoadHarJsonNormal:
    """Normal (non-LFS) loading path."""

    def test_loads_valid_har(self, tmp_path: Path) -> None:
        har_file = tmp_path / "modem.har"
        har_file.write_text(json.dumps(MINIMAL_HAR), encoding="utf-8")

        result = load_har_json(har_file)

        assert result == MINIMAL_HAR

    def test_accepts_string_path(self, tmp_path: Path) -> None:
        har_file = tmp_path / "modem.har"
        har_file.write_text(json.dumps(MINIMAL_HAR), encoding="utf-8")

        result = load_har_json(str(har_file))

        assert result == MINIMAL_HAR

    def test_raises_on_invalid_json(self, tmp_path: Path) -> None:
        har_file = tmp_path / "bad.har"
        har_file.write_text("not json", encoding="utf-8")

        with pytest.raises(json.JSONDecodeError):
            load_har_json(har_file)

    def test_raises_on_missing_file(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            load_har_json(tmp_path / "missing.har")


class TestLoadHarJsonLfsDetection:
    """LFS pointer detection and recovery."""

    def test_detects_lfs_pointer(self, tmp_path: Path) -> None:
        har_file = tmp_path / "modem.har"
        har_file.write_text(LFS_POINTER, encoding="utf-8")

        # Mock subprocess so the test doesn't actually invoke `git lfs pull`
        # against the surrounding repository (which would have side effects
        # on the working tree / index).
        with (
            patch("subprocess.run", side_effect=FileNotFoundError),
            pytest.raises(LfsPointerError, match="Git LFS pointer"),
        ):
            load_har_json(har_file)

    def test_error_message_includes_install_instructions(self, tmp_path: Path) -> None:
        har_file = tmp_path / "modem.har"
        har_file.write_text(LFS_POINTER, encoding="utf-8")

        with (
            patch("subprocess.run", side_effect=FileNotFoundError),
            pytest.raises(LfsPointerError, match="git lfs install"),
        ):
            load_har_json(har_file)

    def test_attempts_git_lfs_pull(self, tmp_path: Path) -> None:
        har_file = tmp_path / "modem.har"
        har_file.write_text(LFS_POINTER, encoding="utf-8")

        with (
            patch("subprocess.run", side_effect=FileNotFoundError) as mock_run,
            pytest.raises(LfsPointerError),
        ):
            load_har_json(har_file)

        mock_run.assert_called_once()
        assert mock_run.call_args[0][0] == ["git", "lfs", "pull"]

    def test_recovers_after_successful_pull(self, tmp_path: Path) -> None:
        har_file = tmp_path / "modem.har"
        har_file.write_text(LFS_POINTER, encoding="utf-8")

        def fake_pull(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
            """Simulate git lfs pull by replacing pointer with real content."""
            har_file.write_text(json.dumps(MINIMAL_HAR), encoding="utf-8")
            return subprocess.CompletedProcess(args=[], returncode=0)

        with patch("subprocess.run", side_effect=fake_pull):
            result = load_har_json(har_file)

        assert result == MINIMAL_HAR

    def test_raises_if_still_pointer_after_pull(self, tmp_path: Path) -> None:
        har_file = tmp_path / "modem.har"
        har_file.write_text(LFS_POINTER, encoding="utf-8")

        # Pull "succeeds" but file is still a pointer (e.g. LFS server unreachable)
        with (
            patch(
                "subprocess.run",
                return_value=subprocess.CompletedProcess(args=[], returncode=0),
            ),
            pytest.raises(LfsPointerError, match="git lfs install"),
        ):
            load_har_json(har_file)

    def test_non_lfs_content_not_detected(self, tmp_path: Path) -> None:
        har_file = tmp_path / "modem.har"
        har_file.write_text(json.dumps({"version": "1.2", "log": {"entries": []}}), encoding="utf-8")

        result = load_har_json(har_file)

        assert result["version"] == "1.2"


def _hnap_entry(
    url: str,
    response_body: str,
    *,
    soap_action: str = "http://purenetworks.com/HNAP1/GetMultipleHNAPs",
) -> dict:
    """Build a minimal HNAP POST HAR entry."""
    return {
        "request": {
            "url": url,
            "method": "POST",
            "headers": [{"name": "SOAPAction", "value": soap_action}],
        },
        "response": {
            "status": 200,
            "content": {"mimeType": "application/json", "text": response_body},
        },
    }


# -----------------------------------------------------------------------
# HNAP merge — merge_hnap_har_responses + helpers
# -----------------------------------------------------------------------


class TestHnapMerge:
    """HNAP response merging and SOAPAction parsing."""

    def test_actions_merged_without_the_result_key(self) -> None:
        """Each action response is merged; GetMultipleHNAPsResult is dropped."""
        merged = merge_hnap_har_responses(
            [_hnap_entry("https://192.168.100.1/HNAP1/", _fixture_text("hnap_multi_response.json"))]
        )

        assert "GetChannelInfoResponse" in merged
        assert "GetMultipleHNAPsResult" not in merged

    def test_login_action_excluded(self) -> None:
        """SOAPAction containing 'Login' is treated as auth, not data."""
        entry = _hnap_entry(
            "https://192.168.100.1/HNAP1/",
            _fixture_text("hnap_multi_response.json"),
            soap_action="http://purenetworks.com/HNAP1/Login",
        )
        assert merge_hnap_har_responses([entry]) == {}

    def test_non_post_excluded(self) -> None:
        """GET request to /HNAP1/ is not treated as HNAP data."""
        entry = _hnap_entry("https://192.168.100.1/HNAP1/", _fixture_text("hnap_multi_response.json"))
        entry["request"]["method"] = "GET"
        assert merge_hnap_har_responses([entry]) == {}

    def test_non_hnap_path_excluded(self) -> None:
        """POST to a non-HNAP path is not treated as HNAP data."""
        entry = _hnap_entry("https://192.168.100.1/api/data", json.dumps({"foo": "bar"}))
        assert merge_hnap_har_responses([entry]) == {}

    def test_missing_soap_action_header_returns_empty(self) -> None:
        """Request without a SOAPAction header has soap_action == '' (empty fallback)."""
        assert get_soap_action({"headers": []}) == ""

    def test_empty_body_skipped(self) -> None:
        """HNAP entry with empty response body contributes nothing."""
        assert merge_hnap_har_responses([_hnap_entry("https://192.168.100.1/HNAP1/", "")]) == {}

    def test_invalid_json_skipped(self) -> None:
        """HNAP entry with malformed JSON contributes nothing."""
        assert merge_hnap_har_responses([_hnap_entry("https://192.168.100.1/HNAP1/", "not valid json {{{")]) == {}

    def test_base64_encoded_body_decoded(self) -> None:
        """HNAP body stored with HAR base64 encoding is decoded before merging."""
        body = _fixture_text("hnap_multi_response.json")
        entry = _hnap_entry("https://192.168.100.1/HNAP1/", base64.b64encode(body.encode("utf-8")).decode("ascii"))
        entry["response"]["content"]["encoding"] = "base64"
        assert "GetChannelInfoResponse" in merge_hnap_har_responses([entry])

    def test_corrupt_base64_body_skipped(self) -> None:
        """HNAP entry with corrupted base64 encoding contributes nothing."""
        entry = _hnap_entry("https://192.168.100.1/HNAP1/", "!!!not-base64!!!")
        entry["response"]["content"]["encoding"] = "base64"
        assert merge_hnap_har_responses([entry]) == {}
