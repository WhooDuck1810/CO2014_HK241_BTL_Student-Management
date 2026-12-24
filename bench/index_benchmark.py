"""Measure the main queries on a large copy of the schema, with and without indexes.

    python bench/index_benchmark.py        # about one minute

Uses its own database, `student_management_bench`, and drops it at the end.
Every query runs 7 times on warm data and the median is reported.
"""
from __future__ import annotations

import os
import statistics
import sys
from pathlib import Path

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import manage  # noqa: E402

NAME, STUDENTS, SECTIONS, PER_STUDENT = "student_management_bench", 100_000, 4_000, 10
QUERIES = {
    "Class list of one section": ("SELECT * FROM enrolment WHERE section_id = 2000", ["enrolment_section_idx"]),
    "Dates of one section": ("SELECT * FROM class_session WHERE section_id = 2000 ORDER BY held_on", ["class_session_section_idx"]),
    "Sections of one lecturer": ("SELECT * FROM section WHERE lecturer_id = (SELECT min(person_id) FROM lecturer)", ["section_lecturer_idx"]),
    "Timetable of one student": ("""SELECT * FROM enrolment e JOIN class_session t USING (section_id)
        WHERE e.student_id = (SELECT min(student_id) + 5000 FROM enrolment)""", ["class_session_section_idx"]),
    "Search a name by its middle": ("SELECT * FROM person WHERE full_name ILIKE '%nt 9999%'", ["person_name_trgm_idx"]),
    "All scores of one component": ("SELECT avg(value) FROM score WHERE component = 'final'", ["score_component_idx"]),
}


def load(conn):
    manage.create_tables(conn)
    # Rules are switched off while loading invented bulk data; keys and checks stay on.
    conn.execute("SET session_replication_role = replica")
    conn.execute(f"""
        CREATE EXTENSION pg_trgm;
        INSERT INTO department VALUES ('CSE', 'Computer Science');
        INSERT INTO person (kind, full_name, email) SELECT 'lecturer', 'Lecturer ' || i, 'l' || i || '@example.edu' FROM generate_series(1, 400) i;
        INSERT INTO lecturer SELECT person_id, 'lecturer', 'L' || person_id, 'CSE', 'Doctor' FROM person;
        INSERT INTO person (kind, full_name, email) SELECT 'student', 'Student ' || i, 's' || i || '@example.edu' FROM generate_series(1, {STUDENTS}) i;
        INSERT INTO student SELECT person_id, 'student', lpad(person_id::text, 7, '0'), 'CSE', 2025 FROM person WHERE kind = 'student';
        INSERT INTO course SELECT 'CO' || i, 'Course ' || i, 3, 'CSE' FROM generate_series(1000, 1399) i;
        INSERT INTO course_component SELECT course_code, c, w FROM course, (VALUES ('midterm', 40), ('final', 60)) v (c, w);
        INSERT INTO semester SELECT 'HK' || i, d, d + 100, d, d, d + 200 FROM (SELECT i, date '2020-01-01' + 150 * (i - 200) AS d FROM generate_series(200, 209) i) x;
        INSERT INTO section (course_code, semester_code, section_no, lecturer_id, capacity)
          SELECT 'CO' || (1000 + i / 10), 'HK' || (200 + i % 10), 'CC01', 1 + i % 400, 1000 FROM generate_series(0, {SECTIONS - 1}) i;
        INSERT INTO class_session (section_id, held_on, first_period, last_period, room)
          SELECT section_id, starts_on + 7 * w, 2, 4, 'R' || section_id FROM section JOIN semester USING (semester_code), generate_series(1, 14) w;
        INSERT INTO enrolment (student_id, section_id)
          SELECT person_id, 1 + (person_id * 7 + k * 397) % {SECTIONS} FROM student, generate_series(1, {PER_STUDENT}) k;
        INSERT INTO score SELECT student_id, section_id, c, round((random() * 10)::numeric, 1) FROM enrolment, (VALUES ('midterm'), ('final')) v (c);
        CREATE INDEX person_name_trgm_idx ON person USING gin (full_name gin_trgm_ops);
        CREATE INDEX score_component_idx ON score (component);
    """)
    conn.commit()
    conn.autocommit = True
    conn.execute("VACUUM ANALYZE")
    conn.autocommit = False


def median_ms(conn, query):
    times = []
    for _ in range(8):
        plan = conn.execute("EXPLAIN (ANALYZE, TIMING OFF, FORMAT JSON) " + query.replace("%", "%%"), ()).fetchone()[0][0]
        times.append(plan["Execution Time"])
    return statistics.median(times[1:]), _scan(plan["Plan"])


def _scan(node):
    """The access method of the largest table scan in the plan."""
    found = [node["Node Type"]] if "Scan" in node["Node Type"] else []
    for child in node.get("Plans", []):
        found += _scan(child).split(", ") if _scan(child) else []
    return ", ".join(dict.fromkeys(found))


def main():
    base = conninfo_to_dict(os.environ.get("OWNER_URL", manage.OWNER_URL))
    admin = psycopg.connect(make_conninfo(**{**base, "dbname": "postgres"}), autocommit=True)
    admin.execute(f"DROP DATABASE IF EXISTS {NAME} WITH (FORCE)")
    admin.execute(f"CREATE DATABASE {NAME}")
    try:
        with psycopg.connect(make_conninfo(**{**base, "dbname": NAME})) as conn:
            load(conn)
            conn.execute("SET max_parallel_workers_per_gather = 0")  # compare access paths, not the number of cores
            conn.commit()
            counts = [conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("person", "class_session", "enrolment", "score")]
            print("Rows: person {:,}, class_session {:,}, enrolment {:,}, score {:,}\n".format(*counts))
            print("| Query | Without index | With index | Faster by | Plan with index |\n|---|---|---|---|---|")
            for name, (query, indexes) in QUERIES.items():
                fast, plan = median_ms(conn, query)
                for index in indexes:
                    conn.execute(f"DROP INDEX {index}")
                slow, _ = median_ms(conn, query)
                conn.rollback()  # brings the index back
                print(f"| {name} | {slow:.2f} ms | {fast:.2f} ms | {slow / fast:.1f}× | {plan} |")
            sizes = conn.execute("""SELECT relname, pg_size_pretty(pg_relation_size(oid)) FROM pg_class WHERE relname IN
                ('enrolment', 'enrolment_section_idx', 'score', 'score_component_idx', 'person', 'person_name_trgm_idx') ORDER BY relname""").fetchall()
            print("\nSizes: " + ", ".join(f"{n} {s}" for n, s in sizes))
            print("\n| Insert 50,000 enrolments | Time |\n|---|---|")
            insert = """EXPLAIN (ANALYZE, FORMAT JSON) INSERT INTO enrolment (student_id, section_id)
                        SELECT person_id, 1 + (person_id * 7 + 5 * 397 + 1) % 4000 FROM student LIMIT 50000 ON CONFLICT DO NOTHING"""
            for label, prepare in (("with enrolment_section_idx", "SELECT 1"), ("without it", "DROP INDEX enrolment_section_idx")):
                times = []
                for _ in range(5):
                    conn.execute(prepare)
                    times.append(conn.execute(insert.replace("%", "%%"), ()).fetchone()[0][0]["Execution Time"])
                    conn.rollback()
                print(f"| {label} | {statistics.median(times):.0f} ms |")
    finally:
        admin.execute(f"DROP DATABASE IF EXISTS {NAME} WITH (FORCE)")


if __name__ == "__main__":
    main()
