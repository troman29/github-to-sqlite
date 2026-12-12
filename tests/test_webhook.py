from click.testing import CliRunner
from github_to_sqlite import cli
import json
import sqlite_utils


USER = {"id": 7, "login": "troman29", "type": "User", "site_admin": False}
REPO = {
    "id": 100,
    "node_id": "R_1",
    "name": "issues",
    "full_name": "windbit/issues",
    "private": True,
    "owner": USER,
    "html_url": "https://github.com/windbit/issues",
    "description": None,
    "fork": False,
    "license": None,
    "default_branch": "main",
}


def issue(number=5, title="Board is slow", state="open"):
    return {
        "id": 900 + number,
        "node_id": "I_{}".format(number),
        "number": number,
        "title": title,
        "user": USER,
        "labels": [],
        "state": state,
        "locked": False,
        "assignee": None,
        "assignees": [],
        "milestone": None,
        "comments": 0,
        "created_at": "2026-08-01T10:00:00Z",
        "updated_at": "2026-08-02T10:00:00Z",
        "closed_at": None,
        "body": "…",
    }


def run(tmp_path, event, payload):
    db_path = str(tmp_path / "github.db")
    result = CliRunner().invoke(
        cli.cli, ["webhook", db_path, "--event", event], input=json.dumps(payload)
    )
    return result, sqlite_utils.Database(db_path)


def test_issue_event_is_saved_without_the_api(tmp_path):
    result, db = run(tmp_path, "issues", {"action": "opened", "issue": issue(), "repository": REPO})
    assert result.exit_code == 0, result.output
    row = db["issues"].get(905)
    assert row["title"] == "Board is slow"
    assert row["repo"] == REPO["id"]
    assert db["repos"].get(REPO["id"])["full_name"] == "windbit/issues"


def test_transfer_keeps_old_addresses_after_following_a_second_transfer(tmp_path):
    from github_to_sqlite.query import read_issue

    middle = {**REPO, "id": 101, "full_name": "windbit/middle", "name": "middle"}
    target = {**REPO, "id": 102, "full_name": "windbit/target", "name": "target"}
    original = issue()
    second = {**issue(9), "id": original["id"]}
    final = issue(11)
    first_move = {"action": "transferred", "repository": REPO, "issue": original,
                  "changes": {"new_repository": middle, "new_issue": second}}
    second_move = {"action": "transferred", "repository": middle, "issue": second,
                   "changes": {"new_repository": target, "new_issue": final}}
    for payload in ({"action": "opened", "repository": REPO, "issue": original}, first_move,
                    second_move, first_move):
        result, _ = run(tmp_path, "issues", payload)
        assert result.exit_code == 0, repr(result.exception)

    for repository, number in [(REPO["full_name"], 5), (middle["full_name"], 9), (target["full_name"], 11)]:
        result = read_issue(tmp_path / "github.db", tmp_path / "receipt.json", repository, number)
        assert result["items"][0]["id"] == final["id"]
        assert result["current"] == {"repo": target["full_name"], "number": 11}
        assert result["aliases"] == [{"repo": "windbit/issues", "number": 5},
                                     {"repo": "windbit/middle", "number": 9}]


def test_second_delivery_updates_the_same_row(tmp_path):
    db_path = str(tmp_path / "github.db")
    for payload in (
        {"action": "opened", "issue": issue(), "repository": REPO},
        {"action": "closed", "issue": issue(state="closed"), "repository": REPO},
    ):
        CliRunner().invoke(cli.cli, ["webhook", db_path, "--event", "issues"], input=json.dumps(payload))
    db = sqlite_utils.Database(db_path)
    assert db["issues"].count == 1
    assert db["issues"].get(905)["state"] == "closed"



def test_removed_label_disappears(tmp_path):
    db_path = str(tmp_path / "github.db")
    bug = {"id": 1, "name": "bug", "color": "red", "default": False, "description": None}
    urgent = {"id": 2, "name": "urgent", "color": "red", "default": False, "description": None}
    for labels in ([bug, urgent], [bug]):
        payload = {"action": "unlabeled", "issue": {**issue(), "labels": labels}, "repository": REPO}
        CliRunner().invoke(cli.cli, ["webhook", db_path, "--event", "issues"], input=json.dumps(payload))
    db = sqlite_utils.Database(db_path)
    assert [row["labels_id"] for row in db["issues_labels"].rows] == [1]


def test_deleted_issue_is_removed(tmp_path):
    db_path = str(tmp_path / "github.db")
    for action in ("opened", "deleted"):
        payload = {"action": action, "issue": issue(), "repository": REPO}
        CliRunner().invoke(cli.cli, ["webhook", db_path, "--event", "issues"], input=json.dumps(payload))
    assert sqlite_utils.Database(db_path)["issues"].count == 0


def test_review_event_is_saved(tmp_path):
    payload = {
        "action": "submitted",
        "review": {"id": 4, "state": "approved", "body": "ок", "user": USER,
                   "submitted_at": "2026-08-19T10:00:00Z", "commit_id": "abc",
                   "html_url": "https://github.com/windbit/issues/pull/5#pullrequestreview-4"},
        "pull_request": {"number": 5},
        "repository": REPO,
    }
    result, db = run(tmp_path, "pull_request_review", payload)
    assert result.exit_code == 0, result.output
    assert db["reviews"].get(4)["state"] == "APPROVED"  # REST шлёт строчными, приводим к виду GraphQL


def test_inline_review_comment_event_is_saved(tmp_path):
    payload = {
        "action": "created",
        "comment": {"id": 11, "pull_request_review_id": 4, "user": USER, "path": "a.py", "line": 3,
                    "body": "тут null", "created_at": "2026-08-19T10:01:00Z",
                    "updated_at": "2026-08-19T10:01:00Z",
                    "pull_request_url": "https://api.github.com/repos/windbit/issues/pulls/5",
                    "html_url": "https://github.com/windbit/issues/pull/5#discussion_r11"},
        "pull_request": {"number": 5},
        "repository": REPO,
    }
    result, db = run(tmp_path, "pull_request_review_comment", payload)
    assert result.exit_code == 0, result.output
    assert db["review_comments"].get(11)["path"] == "a.py"


def test_issue_type_survives_the_internal_marker(tmp_path):
    typed = {**issue(), "type": {"id": 1, "name": "Bug", "color": "red"}}
    _, db = run(tmp_path, "issues", {"action": "opened", "issue": typed, "repository": REPO})
    row = db["issues"].get(905)
    assert row["issue_type"] == "Bug"
    assert row["type"] == "issue"  # метка тулы «задача против PR» на месте


def test_milestone_event_is_saved(tmp_path):
    payload = {
        "action": "edited",
        "milestone": {"id": 77, "number": 3, "title": "0.5", "description": "", "state": "open",
                      "created_at": "2026-08-01T00:00:00Z", "updated_at": "2026-08-02T00:00:00Z",
                      "due_on": None, "closed_at": None, "creator": USER, "open_issues": 4, "closed_issues": 1},
        "repository": REPO,
    }
    result, db = run(tmp_path, "milestone", payload)
    assert result.exit_code == 0, result.output
    assert db["milestones"].get(77)["title"] == "0.5"


def test_unknown_event_fails_loudly(tmp_path):
    result, _ = run(tmp_path, "star", {"repository": REPO})
    assert result.exit_code != 0
    assert "nothing to save" in result.output


def test_payload_without_repository_fails(tmp_path):
    result, _ = run(tmp_path, "issues", {"issue": issue()})
    assert result.exit_code != 0
    assert "no repository" in result.output
