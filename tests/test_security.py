"""What each group can see and change, checked in the database itself."""
import pytest
from psycopg.errors import InsufficientPrivilege


def count(conn, query, *params):
    return conn.execute(f"SELECT count(*) AS n FROM {query}", params).fetchone()["n"]


def test_student_sees_only_own_rows(db):
    with db.connect("student1@example.edu") as conn:
        for table in ("student", "section_result", "score", "enrolment", "attendance", "student_summary"):
            column = "person_id" if table == "student" else "student_id"
            assert count(conn, table) > 0
            assert count(conn, f"{table} WHERE {column} <> current_person()") == 0
        assert count(conn, "person WHERE kind = 'student'") == 1


@pytest.mark.parametrize("statement", [
    "UPDATE score SET value = 10", "INSERT INTO score VALUES (1, 1, 'final', 10)", "SELECT * FROM account", "SELECT * FROM score_log",
    "SELECT phone FROM person", "UPDATE section SET capacity = 99", "SELECT * FROM account_for('admin@example.edu')", "UPDATE semester SET enrol_to = 'infinity'",
    "INSERT INTO enrolment (student_id, section_id) SELECT current_person() + 1, max(section_id) FROM section"])
def test_student_cannot(db, statement):
    with pytest.raises(InsufficientPrivilege), db.connect("student1@example.edu") as conn:
        conn.execute(statement)


def test_lecturer_works_only_in_own_sections(db):
    with db.connect("lecturer2@example.edu") as conn:
        assert count(conn, "enrolment") > 0
        assert count(conn, "enrolment e JOIN section s USING (section_id) WHERE s.lecturer_id <> current_person()") == 0
        assert conn.execute("UPDATE score SET value = 10 WHERE section_id IN (SELECT section_id FROM section WHERE lecturer_id <> current_person())").rowcount == 0
        with pytest.raises(InsufficientPrivilege):
            conn.execute("INSERT INTO score SELECT 1, section_id, 'final', 10 FROM section WHERE lecturer_id <> current_person() AND semester_code = 'HK261' LIMIT 1")
        conn.rollback()


def test_admin_cannot_change_scores_or_the_derived_count(db):
    for statement in ("UPDATE score SET value = 10", "UPDATE section SET enrolled_count = 0", "DELETE FROM score_log"):
        with pytest.raises(InsufficientPrivilege), db.connect("admin@example.edu") as conn:
            conn.execute(statement)


def test_application_login_has_no_rights_of_its_own(owner):
    owner.execute("SET ROLE sms_app")
    with pytest.raises(InsufficientPrivilege):
        owner.execute("SELECT * FROM person")


def test_every_table_with_personal_data_has_row_security(owner):
    rows = owner.execute("SELECT relname FROM pg_class WHERE relkind = 'r' AND relnamespace = 'public'::regnamespace AND relrowsecurity").fetchall()
    assert {r["relname"] for r in rows} == {"person", "student", "enrolment", "score", "attendance", "score_log"}


def test_error_messages_do_not_reveal_the_results_of_others(db, section):
    """The rule trigger runs before row-level security, so it must refuse first."""
    with pytest.raises(InsufficientPrivilege, match="only themselves"), db.connect("student1@example.edu") as conn:
        conn.execute("INSERT INTO enrolment (student_id, section_id) SELECT current_person() + 1, %s", (section("CO2013"),))
