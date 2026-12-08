from __future__ import annotations

import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from omnix_cli.cli.commands import issues
from omnix_cli.cli.main import app

ISSUE_ID = "0560d22c-4047-4c33-b30c-dce343a522eb"
TARGET_ID = "78a70ccc-78fb-4ab5-b404-9236a3419ec5"


class FakeApi:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str, dict | None]] = []

    def request(self, method: str, path: str, payload: dict | None = None):
        self.requests.append((method, path, payload))
        if method == "GET":
            return [
                {
                    "id": ISSUE_ID,
                    "state": "open",
                    "repository_full_name": "acme/app",
                    "issue_number": 14,
                    "title": "Keep issue context",
                    "html_url": "https://github.com/acme/app/issues/14",
                    "links": [],
                }
            ]
        if path.endswith("/links"):
            return payload
        return {"synced": 1}

    def close(self) -> None:
        pass


def test_issues_command_lists_synced_workspace_issues(monkeypatch, tmp_path: Path) -> None:
    fake = FakeApi()
    monkeypatch.setattr(issues, "_api", lambda workspace: fake)

    result = CliRunner().invoke(app, ["issues", "list", "--workspace", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "acme/app #14: Keep issue context" in result.output
    assert f"Issue ID: {ISSUE_ID}" in result.output
    assert fake.requests[0][0:2] == ("GET", "/github/issues?state=all")
    linked = CliRunner().invoke(
        app,
        [
            "issues",
            "link",
            ISSUE_ID,
            "--type",
            "task",
            "--target-id",
            TARGET_ID,
            "--workspace",
            str(tmp_path),
        ],
    )
    assert linked.exit_code == 0, linked.output
    assert f"Linked GitHub issue to task {TARGET_ID}" in linked.output
    assert fake.requests[-1] == (
        "POST",
        f"/github/issues/{ISSUE_ID}/links",
        {"linked_type": "task", "linked_id": TARGET_ID},
    )


def test_issues_command_syncs_selected_repository(monkeypatch, tmp_path: Path) -> None:
    fake = FakeApi()
    monkeypatch.setattr(issues, "_api", lambda workspace: fake)

    result = CliRunner().invoke(app, ["issues", "sync", "acme/app", "--workspace", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "Synced 1 GitHub issues" in result.output
    assert fake.requests[0][0:2] == ("POST", "/github/sync?repository=acme%2Fapp&state=all")


@pytest.mark.parametrize("repository", [None, "acme", "acme/", "/app", "acme/app/extra"])
def test_issues_sync_rejects_invalid_repository_before_connecting(
    monkeypatch, tmp_path: Path, repository: str | None
) -> None:
    def fail_api(workspace: Path):
        raise AssertionError("The Omnix client must not be created for invalid input.")

    monkeypatch.setattr(issues, "_api", fail_api)
    args = ["issues", "sync"] + ([repository] if repository is not None else [])

    result = CliRunner().invoke(app, [*args, "--workspace", str(tmp_path)])

    # Typer wraps the error box and adds ANSI colors on some CI runners, so compare
    # the text without color codes, box characters, and line breaks.
    plain = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    message = " ".join(plain.replace("│", " ").split())
    assert result.exit_code == 2
    assert "omnix issues sync OWNER/REPOSITORY" in message
    assert "omnix issues sync acme/app" in message


def test_real_omnix_api_reaches_local_fixture(omnix_http, capsys) -> None:
    from urllib.parse import urlsplit

    from omnix_cli.integrations.omnix_auth import API_PREFIX

    assert urlsplit(omnix_http.api_url).hostname == "127.0.0.1"
    assert omnix_http.workspace.is_dir()
    client = omnix_http.client()
    result = client.request("GET", "/github/issues?state=all")

    assert result[0]["issue_number"] == 14
    assert result[0]["title"] == "Fixture issue"
    assert omnix_http.requests == [("GET", API_PREFIX + "/github/issues?state=all")]
    assert omnix_http.authenticated == [True]
    captured = capsys.readouterr()
    assert captured.out == captured.err == ""
