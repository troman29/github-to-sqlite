"""Bounded read-only GitHub mirror queries; the importer owns all writes."""
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from github_to_sqlite.transfers import resolve_issue_address

FRESHNESS_SECONDS = 7200
MAX_STATE_BYTES = 1024 * 1024
MAX_BODY_CHARS = 16000


def open_reader(database: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{quote(str(database.resolve()))}?mode=ro", uri=True, timeout=0.1)
    connection.row_factory = sqlite3.Row
    return connection


def read_issue(database: Path, state_path: Path, repository: str, number: int) -> dict:
    if number < 1 or len(repository.split("/")) != 2:
        raise ValueError("Invalid issue reference")
    freshness = read_freshness(state_path)
    try:
        with closing(open_reader(database)) as connection:
            connection.execute("begin")
            current, aliases = resolve_issue_address(connection, repository, number)
            rows = connection.execute(
                "select i.id, i.number, i.title, substr(i.body, 1, ?) as body, "
                "i.state, i.updated_at, r.full_name as repository "
                "from issues i join repos r on r.id = i.repo "
                "where r.full_name = ? collate nocase and i.number = ? and i.type = 'issue' limit 1",
                (MAX_BODY_CHARS, *current),
            ).fetchall()
    except sqlite3.OperationalError:
        return {"availability": "unavailable", "reason": "mirror-unavailable", "freshness": freshness}
    response = {"availability": "available", "items": [dict(row) for row in rows], "freshness": freshness}
    if aliases:
        response.update(current={"repo": current[0], "number": current[1]}, aliases=aliases)
    return response


def read_pull_request(database: Path, state_path: Path, repository: str, number: int) -> dict:
    freshness = read_freshness(state_path)
    try:
        with closing(open_reader(database)) as connection:
            rows = connection.execute(
                "select p.number, p.title, u.login as author, p.head as head_sha, "
                "r.full_name as repository from pull_requests p join repos r on r.id = p.repo "
                "join users u on u.id = p.user where r.full_name = ? and p.number = ? limit 1",
                (repository, number),
            ).fetchall()
    except sqlite3.OperationalError:
        return {"availability": "unavailable", "reason": "mirror-unavailable", "freshness": freshness}
    return {"availability": "available", "items": [dict(row) for row in rows], "freshness": freshness}


def read_freshness(path: Path) -> dict:
    try:
        with path.open("rb") as stream:
            encoded = stream.read(MAX_STATE_BYTES + 1)
        if len(encoded) > MAX_STATE_BYTES:
            return {"status": "unknown"}
        receipt = json.loads(encoded)
        completed = receipt.get("lastSuccessfulCompleteSync")
        if not completed:
            return {"status": "unknown"}
        timestamp = datetime.fromisoformat(completed.replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            return {"status": "unknown"}
        age = (datetime.now(timezone.utc) - timestamp).total_seconds()
        if age < 0:
            return {"status": "unknown"}
    except (OSError, ValueError, TypeError, AttributeError):
        return {"status": "unknown"}
    return {"status": "stale" if age > FRESHNESS_SECONDS or receipt.get("failed") else "fresh",
            "lastSuccessfulCompleteSync": completed, "ageSeconds": age,
            "coverage": receipt.get("coverage", [])}
