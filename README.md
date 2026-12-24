# Campus Records: Student Management on PostgreSQL

Assignment of **CO2014 Database Systems Lab, HK241** (topic: learning and teaching), Ho Chi Minh City University of Technology.

Courses, sections, timetable, enrolment, scores and attendance. The rules live in the database: constraints, triggers and row-level security hold for the web application, for `psql` and for any future program. The web application is written in Flask.

![Enrolment](docs/screenshots/enrolment.png)

## Run it

You need Python 3.11 or newer and PostgreSQL 16 or newer (tested on 18). With Docker, the database is one command:

```bash
docker run -d --name campus-db -p 127.0.0.1:5432:5432 -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=student_management postgres:18
```

Then:

```bash
pip install -r requirements.txt
python manage.py init
python -m flask --app app run
```

Open <http://localhost:5000>. For another server, set `OWNER_URL` (creates the tables) and `DATABASE_URL` (used by the application). `manage.py init` creates four roles in the server: `sms_admin`, `sms_lecturer`, `sms_student` and `sms_app`.

| Demo account | Password | Role |
|---|---|---|
| admin@example.edu | demo-pass-123 | Administrator |
| lecturer1@example.edu to lecturer4@example.edu | demo-pass-123 | Lecturer |
| student1@example.edu to student60@example.edu | demo-pass-123 | Student |

`trust` and the demo passwords are for a local trial only.

## What is inside

| Path | Content |
|---|---|
| `sql/01_schema.sql` | 17 tables with keys, checks and exclusion constraints |
| `sql/02_rules.sql` | triggers: prerequisites, seats, timetable clashes, credit limit, score history |
| `sql/03_views.sql` | totals, letter grades, GPA, statistics, timetable |
| `sql/04_security.sql` | user groups, privileges, row-level security |
| `sql/examples.sql` | example queries to run in `psql` |
| `app/` | web application |
| `bench/` | index benchmark; the same accidents with a CSV file and with PostgreSQL |
| `tests/` | 46 tests of rules, permissions and pages |

[Report](docs/REPORT.md) ([PDF](docs/REPORT.pdf)): requirements, ERD, mapping, normalisation, permissions, benchmark.

## Tests

```bash
python -m pytest                    # creates and uses its own database, student_management_test
python bench/index_benchmark.py     # about 40 s, own database
python bench/file_vs_database.py    # about 6 s
```

## About this repository

A new design made after the course ended, not the group submission. Written with AI assistance (Claude Code). All people and results are invented.
