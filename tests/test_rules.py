"""Integrity rules, tried directly in SQL so that no application code can hide a gap."""
import psycopg
import pytest
from psycopg.errors import CheckViolation, ExclusionViolation, ForeignKeyViolation, RaiseException, UniqueViolation


def new_student(conn, code="9900001"):
    pid = conn.execute("INSERT INTO person (kind, full_name, email) VALUES ('student', 'New', %s) RETURNING person_id", (f"{code}@example.edu",)).fetchone()["person_id"]
    conn.execute("INSERT INTO student (person_id, student_code, dept_code, intake_year) VALUES (%s, %s, 'CSE', 2025)", (pid, code))
    return pid


def enrol(conn, student, section):
    conn.execute("INSERT INTO enrolment (student_id, section_id) VALUES (%s, %s)", (student, section))


def test_a_person_is_student_or_lecturer_not_both(owner):
    pid = new_student(owner)
    with pytest.raises(ForeignKeyViolation):
        owner.execute("INSERT INTO lecturer (person_id, staff_code, dept_code, degree) VALUES (%s, 'X1', 'CSE', 'Master')", (pid,))


def test_email_is_unique_without_regard_to_case(owner):
    with pytest.raises(UniqueViolation):
        owner.execute("INSERT INTO person (kind, full_name, email) VALUES ('staff', 'X', 'ADMIN@example.edu')")


@pytest.mark.parametrize("weights", [[60], [60, 50], []])
def test_course_weights_add_up_to_100(owner, weights):
    owner.execute("INSERT INTO course VALUES ('CO9999', 'X', 3, 'CSE')")
    for part, weight in zip(("midterm", "final"), weights):
        owner.execute("INSERT INTO course_component VALUES ('CO9999', %s, %s)", (part, weight))
    with pytest.raises(RaiseException, match="not 100"):
        owner.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_prerequisites_have_no_cycle(owner):
    with pytest.raises(RaiseException, match="already depends"):  # CO2013 -> CO2003 -> CO1027 -> CO1005
        owner.execute("INSERT INTO prerequisite VALUES ('CO1005', 'CO2013')")


def test_semesters_do_not_overlap(owner):
    with pytest.raises(ExclusionViolation):
        owner.execute("INSERT INTO semester SELECT 'HK999', starts_on + 5, ends_on + 5, enrol_from, enrol_to, grades_due + 5 FROM semester WHERE semester_code = 'HK262'")


def test_one_room_one_class(owner, section):
    with pytest.raises(ExclusionViolation):
        owner.execute("""INSERT INTO class_session (section_id, held_on, first_period, last_period, room)
                         SELECT %s, held_on, last_period, last_period + 1, room FROM class_session WHERE section_id = %s LIMIT 1""", (section("CO3117"), section("CO2013")))


def test_a_lecturer_teaches_one_class_at_a_time(owner, section):
    with pytest.raises(RaiseException, match="already teaches"):
        owner.execute("""INSERT INTO class_session (section_id, held_on, first_period, last_period, room)
                         SELECT %s, held_on, first_period, last_period, 'OTHER' FROM class_session WHERE section_id = %s LIMIT 1""", (section("CO2013", "CC02"), section("CO2013")))


def test_changing_the_lecturer_checks_the_timetable(owner, section):  # CO3049 and CO2013 CC01 overlap on Tuesday
    with pytest.raises(RaiseException, match="already teaches"):
        owner.execute("UPDATE section SET lecturer_id = (SELECT lecturer_id FROM section WHERE section_id = %s) WHERE section_id = %s", (section("CO2013"), section("CO3049")))


def test_sessions_stay_inside_the_semester(owner, section):
    with pytest.raises(RaiseException, match="outside the semester"):
        owner.execute("CALL plan_sessions(%s, 6, 1, 2, 'Z', '{40}')", (section("CO2013"),))


def test_enrolment_needs_the_prerequisite(owner, section):
    with pytest.raises(RaiseException, match="CO3117 requires a pass in CO1007, MT1007"):
        enrol(owner, new_student(owner), section("CO3117"))


def test_enrolment_window(owner, section):
    with pytest.raises(RaiseException, match="is open from"):
        enrol(owner, new_student(owner), section("CO2003", semester="HK261"))


def test_same_course_once_per_semester(owner, section):
    pid = new_student(owner)
    enrol(owner, pid, section("MT1003"))
    owner.execute("INSERT INTO section (course_code, semester_code, section_no, lecturer_id, capacity) SELECT course_code, semester_code, 'CC09', lecturer_id, 5 FROM section WHERE section_id = %s", (section("MT1003"),))
    with pytest.raises(RaiseException, match="Already enrolled"):
        enrol(owner, pid, section("MT1003", "CC09"))


def test_timetable_clash_and_credit_limit(owner, section):
    pid = new_student(owner)
    owner.execute("DELETE FROM prerequisite")
    enrol(owner, pid, section("CO2013"))
    with owner.transaction(), pytest.raises(RaiseException, match="clashes with CO2013 CC01"):
        with owner.transaction():
            enrol(owner, pid, section("CO3049"))
    for number, code in enumerate(("CO9001", "CO9002")):
        owner.execute("INSERT INTO course VALUES (%s, 'X', 9, 'CSE')", (code,))
        owner.execute("INSERT INTO section (course_code, semester_code, section_no, lecturer_id, capacity) SELECT %s, 'HK262', 'CC01', min(person_id), 5 FROM lecturer", (code,))
    enrol(owner, pid, section("CO9001"))
    with pytest.raises(RaiseException, match="At most 21 credits"):
        enrol(owner, pid, section("CO9002"))


def test_derived_count_follows_enrolment(owner, section):
    lab, pid = section("CO2014"), new_student(owner)
    count = lambda: owner.execute("SELECT enrolled_count FROM section WHERE section_id = %s", (lab,)).fetchone()["enrolled_count"]  # noqa: E731
    enrol(owner, pid, lab)
    assert count() == 1
    owner.execute("DELETE FROM enrolment WHERE student_id = %s", (pid,))
    assert count() == 0


def test_capacity_cannot_drop_below_the_count(owner, section):
    with pytest.raises(CheckViolation):
        owner.execute("UPDATE section SET capacity = 1 WHERE section_id = %s", (section("CO3117", semester="HK261"),))


def test_last_seat_under_concurrency(db, owner, section):
    """Twelve connections want the two seats of the lab at the same moment."""
    from concurrent.futures import ThreadPoolExecutor
    lab = section("CO2014")
    with db.connect() as conn:
        students = [r["person_id"] for r in conn.execute("SELECT person_id FROM student ORDER BY 1 LIMIT 12")]

    def attempt(student):
        try:
            with db.connect() as conn:
                enrol(conn, student, lab)
            return "ok"
        except psycopg.Error as error:
            return error.diag.message_primary
    with ThreadPoolExecutor(12) as pool:
        answers = list(pool.map(attempt, students))
    with db.connect() as conn:
        rows = conn.execute("SELECT count(*) AS n, (SELECT enrolled_count FROM section WHERE section_id = %s) AS c FROM enrolment WHERE section_id = %s", (lab, lab)).fetchone()
        conn.execute("DELETE FROM enrolment WHERE section_id = %s", (lab,))
    assert answers.count("ok") == 2 and answers.count("CO2014 CC01 is full.") == 10
    assert (rows["n"], rows["c"]) == (2, 2)


def test_attendance_only_for_enrolled_students(owner, section):
    lesson = owner.execute("SELECT session_id, section_id FROM class_session WHERE section_id = %s LIMIT 1", (section("CO3117", semester="HK261"),)).fetchone()
    with pytest.raises(ForeignKeyViolation):
        owner.execute("INSERT INTO attendance VALUES (%s, %s, %s, 'present')", (new_student(owner), lesson["session_id"], lesson["section_id"]))


def test_score_rules_and_history(owner, section):
    ml = section("CO3117", semester="HK261")
    student = owner.execute("SELECT min(student_id) AS s FROM enrolment WHERE section_id = %s", (ml,)).fetchone()["s"]
    owner.execute("INSERT INTO score VALUES (%s, %s, 'final', 7)", (student, ml))
    owner.execute("UPDATE score SET value = 8 WHERE student_id = %s AND section_id = %s AND component = 'final'", (student, ml))
    log = owner.execute("SELECT old_value, new_value FROM score_log WHERE component = 'final' AND student_id = %s AND section_id = %s ORDER BY log_id", (student, ml)).fetchall()
    assert [(r["old_value"], r["new_value"]) for r in log][-2:] == [(None, 7), (7, 8)]
    with owner.transaction(), pytest.raises(RaiseException, match='no "midterm" score'):
        with owner.transaction():
            owner.execute("INSERT INTO score VALUES (%s, %s, 'midterm', 7)", (student, ml))
    with pytest.raises(CheckViolation):
        owner.execute("UPDATE score SET value = 10.5 WHERE student_id = %s AND section_id = %s", (student, ml))


def test_scores_are_final_after_the_deadline(owner, section):
    with pytest.raises(RaiseException, match="Scores can be changed from"):
        owner.execute("UPDATE score SET value = 10 WHERE section_id = %s", (section("MT1003", semester="HK251"),))


def test_total_letter_and_gpa(owner):
    pid = new_student(owner)
    owner.execute("ALTER TABLE enrolment DISABLE TRIGGER enrolment_is_allowed; ALTER TABLE score DISABLE TRIGGER score_is_allowed")
    sections = owner.execute("SELECT section_id, course_code FROM section WHERE semester_code = 'HK251' ORDER BY course_code").fetchall()
    # CO1005: 10/30/20/40, 3 credits; CO1007 and MT1003: 10/20/30/40, 4 credits
    marks = {"CO1005": (10, 8, 7, 9), "CO1007": (5, 3, 2, 3), "MT1003": (6, 6, None, 6)}
    for s in sections:
        enrol(owner, pid, s["section_id"])
        for part, value in zip(("exercise", "assignment", "midterm", "final"), marks[s["course_code"]]):
            if value is not None:
                owner.execute("INSERT INTO score VALUES (%s, %s, %s, %s)", (pid, s["section_id"], part, value))
    got = {r["course_code"]: (r["total"] and float(r["total"]), r["letter"], r["passed"]) for r in owner.execute("SELECT * FROM section_result WHERE student_id = %s", (pid,))}
    assert got == {"CO1005": (8.4, "B+", True), "CO1007": (2.9, "F", False), "MT1003": (None, None, None)}
    summary = owner.execute("SELECT credits_earned, gpa FROM student_summary WHERE student_id = %s", (pid,)).fetchone()
    assert (int(summary["credits_earned"]), float(summary["gpa"])) == (3, 1.5)  # (3 * 3.5 + 4 * 0) / 7
