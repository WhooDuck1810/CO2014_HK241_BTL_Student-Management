import os
import re
import sys
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import manage  # noqa: E402
from app import create_app  # noqa: E402

TEST_DB = "student_management_test"


@pytest.fixture(scope="session")
def owner_url():
    """A separate database, created from scratch, so tests never touch real data."""
    base = conninfo_to_dict(os.environ.get("OWNER_URL", manage.OWNER_URL))
    with psycopg.connect(make_conninfo(**{**base, "dbname": "postgres"}), autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {TEST_DB}")
    url = make_conninfo(**{**base, "dbname": TEST_DB})
    with psycopg.connect(url) as conn:
        manage.create_tables(conn)
        manage.seed(conn, students=30)
    return url


class Database:
    """Opens transactions as the owner or as one person, the way the application does."""

    def __init__(self, url):
        self.url = url

    def connect(self, email=None):
        conn = psycopg.connect(self.url, row_factory=dict_row)
        if email:
            person = conn.execute("SELECT person_id, kind FROM person WHERE email = %s", (email,)).fetchone()
            role = {"staff": "sms_admin", "lecturer": "sms_lecturer", "student": "sms_student"}[person["kind"]]
            conn.execute("SELECT set_config('app.person_id', %s, false)", (str(person["person_id"]),))
            conn.execute(f"SET ROLE {role}")
        return conn


@pytest.fixture()
def db(owner_url):
    return Database(owner_url)


@pytest.fixture()
def owner(db):
    conn = db.connect()
    yield conn
    conn.rollback()
    conn.close()


@pytest.fixture()
def section(owner):
    def find(course, number="CC01", semester="HK262"):
        return owner.execute("SELECT section_id FROM section WHERE course_code = %s AND section_no = %s AND semester_code = %s",
                             (course, number, semester)).fetchone()["section_id"]
    return find


@pytest.fixture()
def browser(owner_url):
    base = conninfo_to_dict(owner_url)
    app = create_app(make_conninfo(**{**base, "user": "sms_app", "password": manage.APP_PASSWORD}))

    def sign_in(email=None, password=manage.DEMO_PASSWORD):
        client = app.test_client()

        def post(path, **data):
            page = client.get("/login").get_data(as_text=True)
            token = re.search(r'name="_token" value="(\w+)"', page).group(1)
            return client.post(path, data={**data, "_token": token}, follow_redirects=True).get_data(as_text=True)
        client.send = post
        if email:
            client.first = post("/login", email=email, password=password)
        return client
    return sign_in
