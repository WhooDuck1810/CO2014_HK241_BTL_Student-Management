"""Data consistency: a CSV file against PostgreSQL, under the same three accidents.

    python bench/file_vs_database.py       # a few seconds

1. Forty people take the last 20 seats of a class at the same time.
2. The program dies in the middle of moving a student from one class to another.
3. Someone writes a score of 95 for a student who does not exist.
"""
from __future__ import annotations

import csv
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import psycopg

URL = os.environ.get("OWNER_URL", "postgresql://postgres@127.0.0.1:5432/student_management")
PEOPLE, SEATS = 40, 20


def read(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.reader(f))


def write(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows)


def enrol_file(args):
    path, student, start = args
    time.sleep(max(0, start - time.time()))
    for _ in range(200):  # Windows may refuse to open a file that is being written
        try:
            rows = read(path)
            if len(rows) >= SEATS:
                return False
            write(path, rows + [[student, "A"]])
            return True
        except OSError:
            time.sleep(0.001)
    return False


def enrol_database(args):
    _, student, start = args
    with psycopg.connect(URL) as conn:
        time.sleep(max(0, start - time.time()))
        conn.execute("SELECT FROM demo_class WHERE name = 'A' FOR UPDATE")
        if conn.execute("SELECT count(*) FROM demo_enrolment WHERE class = 'A'").fetchone()[0] >= SEATS:
            return False
        conn.execute("INSERT INTO demo_enrolment VALUES (%s, 'A')", (student,))
        return True


def together(work, path):
    with ProcessPoolExecutor(8) as pool:
        list(pool.map(abs, range(8)))  # start the workers first
        start = time.time() + 0.5
        return sum(pool.map(work, [(path, i, start) for i in range(PEOPLE)]))


CRASH_FILE = """
import csv, os, sys
rows = list(csv.reader(open(sys.argv[1], newline='')))
rows = [r for r in rows if r != ['1', 'A']]
csv.writer(open(sys.argv[1], 'w', newline='')).writerows(rows)   # removed from A
os._exit(1)                                                      # power cut before adding to B
"""
CRASH_DATABASE = """
import os, sys, psycopg
conn = psycopg.connect(sys.argv[1])
conn.execute("DELETE FROM demo_enrolment WHERE student = 1 AND class = 'A'")
os._exit(1)
"""


def main():
    path = Path(tempfile.mkdtemp()) / "enrolment.csv"
    table = [["Accident", "CSV file", "PostgreSQL"]]
    with psycopg.connect(URL, autocommit=True) as conn:
        try:
            conn.execute("""DROP TABLE IF EXISTS demo_enrolment, demo_class;
                CREATE TABLE demo_class (name text PRIMARY KEY);
                CREATE TABLE demo_enrolment (student integer CHECK (student < 1000), class text REFERENCES demo_class,
                                             score numeric CHECK (score BETWEEN 0 AND 10), PRIMARY KEY (student, class));
                INSERT INTO demo_class VALUES ('A'), ('B')""")
            count = lambda where="true": conn.execute(f"SELECT count(*) FROM demo_enrolment WHERE {where}").fetchone()[0]  # noqa: E731

            write(path, [])
            told_file, told_db = together(enrol_file, path), together(enrol_database, path)
            stored = [r for r in read(path) if len(r) == 2]
            table.append([f"{PEOPLE} people, {SEATS} seats", f"{told_file} were told yes, {len(stored)} are stored", f"{told_db} were told yes, {count()} are stored"])

            write(path, [["1", "A"]])
            subprocess.run([sys.executable, "-c", CRASH_FILE, str(path)], check=False)
            conn.execute("DELETE FROM demo_enrolment; INSERT INTO demo_enrolment VALUES (1, 'A')")
            subprocess.run([sys.executable, "-c", CRASH_DATABASE, URL], check=False)
            table.append(["Crash while moving a student", "in class A" if ["1", "A"] in read(path) else "in no class at all",
                          "still in class A" if count("student = 1 AND class = 'A'") else "lost"])

            write(path, [["99999", "A", "95"]])
            try:
                conn.execute("INSERT INTO demo_enrolment VALUES (99999, 'A', 95)")
                answer = "accepted"
            except psycopg.errors.CheckViolation:
                answer = "refused"
            table.append(["Score 95 for unknown student", "accepted" if read(path) else "refused", answer])
        finally:
            conn.execute("DROP TABLE IF EXISTS demo_enrolment, demo_class")
    print("| " + " | ".join(table[0]) + " |\n|---|---|---|")
    for row in table[1:]:
        print("| " + " | ".join(row) + " |")


if __name__ == "__main__":
    main()
