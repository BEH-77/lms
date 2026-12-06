"""Shared PostgreSQL connection. A connection context commits or rolls back and closes."""
import os

import psycopg
from psycopg import sql


def connect_db():
    return psycopg.connect(dbname=os.getenv("PGDATABASE") or "lms", connect_timeout=5)


get_connection = connect_db  # Name already used by the student submissions branch.


def begin_write(cur):
    # Coordinate with the existing LMS writer before acquiring any table locks.
    cur.execute("SELECT pg_advisory_xact_lock(1935897199, 1818321779)")


def next_id(cur, table):
    keys = {"login": "login_id", "person": "per_id", "hint": "hint_id",
            "hint_authoring_session": "session_id", "hint_authoring_log": "log_id",
            "hint_feedback": "feedback_id"}
    column = sql.Identifier(keys[table])
    relation = sql.Identifier("public", table)
    cur.execute(sql.SQL("LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE").format(relation))
    cur.execute(sql.SQL("SELECT greatest(coalesce(max({}),0),0)+1 AS id FROM {}")
                .format(column, relation))
    # Works with both tuple cursors and dict cursors.
    row = cur.fetchone()
    return row["id"] if isinstance(row, dict) else row[0]
