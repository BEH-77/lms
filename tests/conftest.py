"""Test fixtures: a throw-away PostgreSQL database built from db/create_database.sql.

Needs a PostgreSQL user that may create databases.  Configure with:
    TEST_ADMIN_DSN   default "dbname=postgres"   (connects here to create the test DB)
The test database is called schola_courses_test and is rebuilt every run -
your real `lms` database is never touched.
"""
import html
import os
import pathlib
import re
import sys

import psycopg2
import psycopg2.extras
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import create_app  # noqa: E402

ADMIN_DSN = os.environ.get("TEST_ADMIN_DSN", "dbname=postgres")
TEST_DB = "schola_courses_test"


def _dsn_for(dbname):
    return re.sub(r"dbname=\S+", f"dbname={dbname}", ADMIN_DSN) if "dbname=" in ADMIN_DSN \
        else ADMIN_DSN.rsplit("/", 1)[0] + "/" + dbname


@pytest.fixture(scope="session")
def test_dsn():
    try:
        admin = psycopg2.connect(ADMIN_DSN)
    except psycopg2.OperationalError as exc:
        pytest.skip(f"PostgreSQL not reachable ({exc}). Set TEST_ADMIN_DSN.")
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute(f"DROP DATABASE IF EXISTS {TEST_DB}")
        cur.execute(f"CREATE DATABASE {TEST_DB}")
    admin.close()
    dsn = _dsn_for(TEST_DB)
    schema = (ROOT / "db" / "create_database.sql").read_text()
    # drop psql meta-commands and the DROP/CREATE DATABASE preamble
    schema = "\n".join(l for l in schema.splitlines()
                       if not l.startswith("\\") and not re.match(r"(DROP|CREATE) DATABASE", l))
    conn = psycopg2.connect(dsn)
    with conn, conn.cursor() as cur:
        cur.execute(schema)
    conn.close()
    return dsn


SEED = """
INSERT INTO course_catalog VALUES ('CSC 1401','Computer Programming','Intro to code.',4),
                                  ('CSC 2302','Data Structures','Stacks and trees.',3);
"""


@pytest.fixture()
def db(test_dsn):
    """Fresh small dataset for every test.
    Teachers 1 and 2; students 101-150 (50 of them); courses: 1 (teacher 1, cap 36),
    2 (teacher 2, cap 40), 3 (teacher 1, tiny: cap 36 but we fill it in tests)."""
    conn = psycopg2.connect(test_dsn, cursor_factory=psycopg2.extras.RealDictCursor)
    cur = conn.cursor()
    cur.execute("TRUNCATE login, course_catalog CASCADE")
    cur.execute(SEED)

    def person(pid, first, last, role):
        cur.execute("INSERT INTO login VALUES (%s,%s,%s,'x',1)",
                    (pid, f"{first.lower()}{pid}@lms.ma", f"{first.lower()}{pid}"))
        cur.execute("INSERT INTO person VALUES (%s,%s,%s,%s,'Moroccan','2000-01-01',%s)",
                    (pid, pid, first, last, f"+2126{pid:08d}"))
        if role == "teacher":
            cur.execute("INSERT INTO teacher VALUES (%s,'Databases','CS','2015-09-01')", (pid,))
        else:
            cur.execute("INSERT INTO student VALUES (%s,'CS',%s)", (pid, f"S{pid:05d}"))

    person(1, "Mehdi", "Amrani", "teacher")
    person(2, "Salma", "Idrissi", "teacher")
    for sid in range(101, 151):
        person(sid, f"Student{sid}", "Test", "student")
    cur.execute("""INSERT INTO course VALUES
        (1,'CSC 1401',1,'Fall',2026,'01',36,0),
        (2,'CSC 2302',2,'Fall',2026,'01',40,0)""")
    conn.commit()
    yield conn
    conn.close()


@pytest.fixture()
def app(test_dsn, db):
    return create_app({"TESTING": True, "DATABASE_URL": test_dsn, "SECRET_KEY": "t"})


def make_client(app, per_id=None, role=None):
    client = app.test_client()
    with client.session_transaction() as s:
        s["_csrf"] = "test-token"
        if per_id:
            s["per_id"], s["role"] = per_id, role
    return client


@pytest.fixture()
def teacher(app):
    return make_client(app, 1, "teacher")


@pytest.fixture()
def other_teacher(app):
    return make_client(app, 2, "teacher")


@pytest.fixture()
def student(app):
    return make_client(app, 101, "student")


@pytest.fixture()
def anon(app):
    return make_client(app)


@pytest.fixture()
def client_for(app):
    return lambda sid: make_client(app, sid, "student")


def post(client, url, **data):
    data.setdefault("csrf_token", "test-token")
    return client.post(url, data=data, follow_redirects=True)


def flashes(response):
    return html.unescape(response.get_data(as_text=True))


def one(db, sql, params=()):
    with db.cursor() as cur:
        cur.execute(sql, params)
        db.commit()
        return cur.fetchone()
