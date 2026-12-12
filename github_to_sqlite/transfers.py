import re
import sqlite3

REPOSITORY = re.compile(r"[A-Za-z0-9][\w.-]*/[A-Za-z0-9][\w.-]*", re.ASCII)
MAX_TRANSFER_ADDRESSES = 64


def record_transfer(connection: sqlite3.Connection, payload: dict) -> None:
    source = address(payload["repository"], payload["issue"])
    changes = payload["changes"]
    destination = address(changes["new_repository"], changes["new_issue"])
    if source == destination:
        raise ValueError("Issue transfer has identical addresses")
    with connection:
        connection.execute("""
            create table if not exists hl_transfers (
                from_repo text, from_number integer, to_repo text, to_number integer, at text,
                primary key (from_repo, from_number))
        """)
        connection.execute("""
            insert into hl_transfers values (?, ?, ?, ?, datetime('now'))
            on conflict(from_repo, from_number) do nothing
        """, (*source, *destination))
        existing = connection.execute("""
            select to_repo, to_number from hl_transfers where from_repo = ? and from_number = ?
        """, source).fetchone()
        if tuple(existing) != destination:
            raise ValueError("Conflicting issue transfer destination")


def address(repository: dict, issue: dict) -> tuple[str, int]:
    name = repository["full_name"]
    number = issue["number"]
    if not REPOSITORY.fullmatch(name) or type(number) is not int or number < 1:
        raise ValueError("Invalid issue transfer address")
    return name.lower(), number


def resolve_issue_address(connection: sqlite3.Connection, repository: str, number: int):
    current = (repository.lower(), number)
    has_history = connection.execute(
        "select 1 from sqlite_master where type = 'table' and name = 'hl_transfers'"
    ).fetchone()
    if not has_history:
        return current, []
    visited = set()
    while True:
        if current in visited or len(visited) >= MAX_TRANSFER_ADDRESSES:
            raise ValueError("Invalid issue transfer chain")
        visited.add(current)
        row = connection.execute("""
            select lower(to_repo), to_number from hl_transfers
            where lower(from_repo) = ? and from_number = ? limit 1
        """, current).fetchone()
        if row is None:
            break
        current = tuple(row)
    aliases = connection.execute("""
        with recursive history(repo, number) as (
            values (?, ?)
            union
            select lower(t.from_repo), t.from_number from hl_transfers t join history h
                on lower(t.to_repo) = h.repo and t.to_number = h.number
            limit ?
        )
        select repo, number from history order by repo, number
    """, (*current, MAX_TRANSFER_ADDRESSES + 1)).fetchall()
    if len(aliases) > MAX_TRANSFER_ADDRESSES:
        raise ValueError("Issue transfer history exceeds the address limit")
    return current, [{"repo": repo, "number": num} for repo, num in aliases if (repo, num) != current]
