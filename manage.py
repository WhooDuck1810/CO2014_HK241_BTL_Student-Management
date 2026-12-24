"""Create the database and load demo data.

    python manage.py init          # create tables; stops if they exist
    python manage.py init --reset  # delete everything in the database first
"""
from __future__ import annotations

import datetime as dt
import os
import random
import sys
from pathlib import Path

import psycopg
from psycopg import sql
from werkzeug.security import generate_password_hash

OWNER_URL = os.environ.get("OWNER_URL", "postgresql://postgres@127.0.0.1:5432/student_management")
APP_PASSWORD = os.environ.get("APP_PASSWORD", "app-local-only")
SQL = Path(__file__).parent / "sql"
DEMO_PASSWORD = "demo-pass-123"


def create_tables(conn, reset=False):
    exists = conn.execute("SELECT to_regclass('public.person') IS NOT NULL").fetchone()[0]
    if exists and not reset:
        sys.exit("The tables exist already. Use --reset to delete all data and start again.")
    if exists:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    for part in ("01_schema", "02_rules", "03_views", "04_security"):
        conn.execute((SQL / f"{part}.sql").read_text(encoding="utf-8"))
    conn.execute(sql.SQL("ALTER ROLE sms_app PASSWORD {}").format(sql.Literal(APP_PASSWORD)))


def seed(conn, students=60):
    """Invented people and results. Dates are relative to today, so enrolment is open in the demo."""
    rng, today = random.Random(7), dt.date.today()
    day = lambda n: today + dt.timedelta(days=n)  # noqa: E731
    run, many = conn.execute, lambda q, rows: conn.cursor().executemany(q, rows)

    many("INSERT INTO department VALUES (%s, %s)", [("CSE", "Computer Science and Engineering"), ("AS", "Applied Science")])
    courses = [("MT1003", "Calculus 1", 4, "AS", (10, 20, 30, 40), []), ("MT1007", "Linear Algebra", 3, "AS", (10, 20, 30, 40), []),
               ("CO1005", "Introduction to Computing", 3, "CSE", (10, 30, 20, 40), []), ("CO1007", "Discrete Structures", 4, "CSE", (10, 20, 30, 40), []),
               ("CO1027", "Programming Fundamentals", 3, "CSE", (10, 30, 20, 40), ["CO1005"]), ("CO2003", "Data Structures and Algorithms", 4, "CSE", (10, 30, 20, 40), ["CO1027"]),
               ("CO2013", "Database Systems", 4, "CSE", (10, 20, 20, 50), ["CO2003"]), ("CO2014", "Database Systems Lab", 1, "CSE", (0, 60, 0, 40), []),
               ("CO3049", "Web Programming", 3, "CSE", (10, 40, 0, 50), ["CO1027"]), ("CO3117", "Machine Learning", 3, "CSE", (10, 40, 0, 50), ["CO1007", "MT1007"])]
    for code, title, credits, dept, weights, _ in courses:
        run("INSERT INTO course VALUES (%s, %s, %s, %s)", (code, title, credits, dept))
        many("INSERT INTO course_component VALUES (%s, %s, %s)",
             [(code, c, w) for c, w in zip(("exercise", "assignment", "midterm", "final"), weights) if w])
    many("INSERT INTO prerequisite VALUES (%s, %s)", [(c[0], r) for c in courses for r in c[5]])

    # Everything is seeded inside open windows; the real dates are set at the end.
    semesters = {"HK251": (-420, -300), "HK252": (-240, -120), "HK261": (-60, 60), "HK262": (75, 195)}
    many("INSERT INTO semester VALUES (%s, %s, %s, %s, %s, %s)",
         [(c, day(a), day(b), day(-500), day(500), day(500)) for c, (a, b) in semesters.items()])
    run("ALTER TABLE score DISABLE TRIGGER score_is_allowed")

    password = generate_password_hash(DEMO_PASSWORD)

    def person(kind, name, email):
        pid = run("INSERT INTO person (kind, full_name, email, phone, birth_date) VALUES (%s, %s, %s, %s, %s) RETURNING person_id",
                  (kind, name, email, f"0900 {rng.randrange(1000000):06d}", dt.date(1975 if kind != "student" else 2005, rng.randint(1, 12), rng.randint(1, 28)))).fetchone()[0]
        run("INSERT INTO account VALUES (%s, %s)", (pid, password))
        return pid

    person("staff", "Demo Admin", "admin@example.edu")
    lecturers = []
    for i, (name, dept, degree, field) in enumerate([("Lecturer One", "CSE", "Doctor", "Databases"), ("Lecturer Two", "CSE", "Doctor", "Machine learning"),
                                                     ("Lecturer Three", "AS", "Master", "Algebra"), ("Lecturer Four", "CSE", "Master", "Programming")], 1):
        pid = person("lecturer", name, f"lecturer{i}@example.edu")
        run("INSERT INTO lecturer (person_id, staff_code, dept_code, degree) VALUES (%s, %s, %s, %s)", (pid, f"L{i:03d}", dept, degree))
        run("INSERT INTO lecturer_specialty VALUES (%s, %s)", (pid, field))
        lecturers.append(pid)
    names = [f"{a} {b}" for a in ("An", "Binh", "Chi", "Dung", "Giang", "Hoa", "Khanh", "Linh") for b in ("Demo", "Mau", "Sample", "Test", "Thu", "Vidu", "Nhap", "Gia")]
    people = []
    for i in range(students):
        pid = person("student", names[i % len(names)], f"student{i + 1}@example.edu")
        run("INSERT INTO student (person_id, student_code, dept_code, intake_year) VALUES (%s, %s, 'CSE', %s)", (pid, f"{2500001 + i}", 2025))
        people.append(pid)

    # semester, course, section, lecturer, capacity, weekday, first period, last period, room
    plan = [("HK251", "MT1003", "CC01", 2, 70, 1, 2, 4, "H1-101"), ("HK251", "CO1005", "CC01", 3, 70, 2, 2, 4, "H1-101"), ("HK251", "CO1007", "CC01", 0, 70, 3, 2, 4, "H1-101"),
            ("HK252", "MT1007", "CC01", 2, 70, 1, 2, 4, "H1-101"), ("HK252", "CO1027", "CC01", 3, 70, 2, 2, 4, "H1-101"),
            ("HK261", "CO2003", "CC01", 3, 35, 1, 2, 4, "H1-201"), ("HK261", "CO2003", "CC02", 3, 35, 1, 7, 9, "H1-201"), ("HK261", "CO3117", "CC01", 1, 70, 4, 2, 4, "H2-301"),
            ("HK262", "CO2013", "CC01", 0, 40, 2, 2, 4, "H1-201"), ("HK262", "CO2013", "CC02", 0, 40, 4, 7, 9, "H1-201"), ("HK262", "CO2014", "CC01", 0, 2, 5, 2, 5, "H6-701"),
            ("HK262", "CO3049", "CC01", 3, 40, 2, 3, 5, "H2-302"), ("HK262", "MT1003", "CC01", 2, 40, 3, 2, 4, "H1-101"), ("HK262", "CO3117", "CC01", 1, 40, 5, 7, 9, "H2-301")]
    ability = {p: rng.gauss(7, 1.3) for p in people}
    weights = {c[0]: [k for k, w in zip(("exercise", "assignment", "midterm", "final"), c[4]) if w] for c in courses}
    for sem, course, number, lec, capacity, weekday, first, last, room in plan:
        sid = run("INSERT INTO section (course_code, semester_code, section_no, lecturer_id, capacity) VALUES (%s, %s, %s, %s, %s) RETURNING section_id",
                  (course, sem, number, lecturers[lec], capacity)).fetchone()[0]
        run("CALL plan_sessions(%s, %s, %s, %s, %s, %s)", (sid, weekday, first, last, room, [2, 3, 4, 5, 6, 7, 8, 10, 11, 12, 13, 14, 15]))
        if sem == "HK262":
            continue
        for p in people:
            try:
                with conn.transaction():
                    run("INSERT INTO enrolment (student_id, section_id) VALUES (%s, %s)", (p, sid))
            except psycopg.errors.RaiseException:
                continue  # prerequisite failed or the section is full: the same rules as in real use
            parts = weights[course] if sem != "HK261" else [k for k in weights[course] if k in ("exercise", "midterm")]
            many("INSERT INTO score VALUES (%s, %s, %s, %s)",
                 [(p, sid, k, round(min(10, max(0, rng.gauss(ability[p], 1.2))) * 4) / 4) for k in parts])
        run("""INSERT INTO attendance SELECT e.student_id, t.session_id, t.section_id,
               CASE WHEN random() < 0.88 THEN 'present' WHEN random() < 0.5 THEN 'late' ELSE 'absent' END
               FROM enrolment e JOIN class_session t USING (section_id) WHERE section_id = %s AND held_on < current_date""", (sid,))
    run("ALTER TABLE score ENABLE TRIGGER score_is_allowed")
    run("DELETE FROM score_log")
    many("UPDATE semester SET enrol_from = %s, enrol_to = %s, grades_due = %s WHERE semester_code = %s",
         [(day(a - 40), day(a - 10), day(b + 14), c) for c, (a, b) in semesters.items() if c != "HK262"] + [(day(-7), day(21), day(209), "HK262")])


if __name__ == "__main__":
    if sys.argv[1:2] != ["init"]:
        sys.exit(__doc__)
    with psycopg.connect(OWNER_URL) as connection:
        create_tables(connection, reset="--reset" in sys.argv)
        seed(connection)
    print("Database ready. Demo accounts are listed in README.md.")
