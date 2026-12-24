# Campus Records: Report

Assignment, CO2014 Database Systems Lab, HK241 · Topic: learning and teaching · Code: <https://github.com/WhooDuck1810/CO2014_HK241_BTL_Student-Management>

## Summary

- 17 tables on PostgreSQL model courses, sections, enrolment, scores and attendance.
- Rules are enforced by the database itself: keys, checks, two exclusion constraints and triggers.
- Three user groups are separated by row-level security, so a mistake in the application cannot show one student's scores to another.
- All tables are in BCNF except where a column is repeated on purpose; section 5 explains each case.
- With one million enrolments, an index makes the class list about 450 times faster. One index that looked useful turned out not to be.

# Part 1: Design

## 1. Data requirements

### 1.1 Strong entities

| Entity | Attributes | Constraints |
|---|---|---|
| Department | code, name | both unique |
| Person | id, full name, e-mail, phone, birth date | e-mail unique without regard to upper and lower case |
| Student (is a Person) | student code, intake year | code has seven digits and is unique |
| Lecturer (is a Person) | staff code, degree, {specialties} | specialties are multivalued |
| Course | code, title, credits, grading components | credits 1 to 10; weights add up to 100 |
| Semester | code, start, end, enrolment period, grading deadline | semesters do not overlap |

### 1.2 Weak entities

| Entity | Identified by | Attributes |
|---|---|---|
| Section | Course and Semester, plus a section number | capacity, *number of students* (derived) |
| Class session | Section, plus date and period | room |
| Course component | Course, plus its kind | weight |

### 1.3 Relationships

| Relationship | Cardinality |
|---|---|
| Person is a Student, a Lecturer or staff | total and disjoint |
| Department offers Course; employs Lecturer; has Student | 1 : N |
| Course requires Course (recursive) | M : N, without cycles |
| Lecturer teaches Section | 1 : N |
| Student enrols in Section | M : N |
| Enrolled student attends Class session | M : N with a state |
| Enrolled student has a score for a Component | M : N with a value |

### 1.4 Rules that a diagram cannot show

1. A student enrols only during the enrolment period, once per course and semester, with all prerequisites passed, without a timetable clash, in a section with a free seat, and with at most 21 credits.
2. A room holds one class at a time; so does a lecturer.
3. Class sessions lie inside their semester.
4. Scores are entered between the start of the semester and the grading deadline, and every change is recorded.
5. Attendance is recorded only for students of that section.

## 2. Entity-relationship diagram

```mermaid
erDiagram
  department ||--o{ course : offers
  department ||--o{ student : has
  department ||--o{ lecturer : employs
  person ||--o| student : "is a"
  person ||--o| lecturer : "is a"
  person ||--o| account : "signs in with"
  lecturer ||--o{ lecturer_specialty : has
  lecturer ||--o{ section : teaches
  course ||--o{ section : "opened as"
  semester ||--o{ section : contains
  course ||--|{ course_component : "graded by"
  course ||--o{ prerequisite : requires
  section ||--o{ class_session : meets
  student ||--o{ enrolment : makes
  section ||--o{ enrolment : receives
  enrolment ||--o{ score : earns
  enrolment ||--o{ attendance : has
  class_session ||--o{ attendance : "taken in"
```

`grade_scale` (letter, minimum score, points) and `score_log` (history) stand alone.

## 3. Mapping to relations

Primary keys are **bold**; foreign keys are marked →.

- department(**dept_code**, name)
- person(**person_id**, kind, full_name, email, phone, birth_date)
- account(**person_id** → person, password_hash)
- student(**person_id** → person, kind, student_code, dept_code → department, intake_year)
- lecturer(**person_id** → person, kind, staff_code, dept_code → department, degree)
- lecturer_specialty(**person_id** → lecturer, **specialty**)
- course(**course_code**, title, credits, dept_code → department)
- course_component(**course_code** → course, **component**, weight)
- prerequisite(**course_code** → course, **required_code** → course)
- semester(**semester_code**, starts_on, ends_on, enrol_from, enrol_to, grades_due)
- section(**section_id**, course_code → course, semester_code → semester, section_no, lecturer_id → lecturer, capacity, enrolled_count)
- class_session(**session_id**, section_id → section, held_on, first_period, last_period, room)
- enrolment(**student_id** → student, **section_id** → section, enrolled_at)
- score(**(student_id, section_id)** → enrolment, **component**, value)
- attendance(**student_id**, **session_id**, section_id, state); (student_id, section_id) → enrolment; (session_id, section_id) → class_session
- grade_scale(**letter**, min_score, points)
- score_log(**log_id**, changed_at, changed_by → person, student_id, section_id, component, old_value, new_value)

Three mapping decisions:

**Specialisation.** One table for the superclass and one for each subclass. The column `kind` is part of the foreign key, and each subclass allows only its own value. A person therefore cannot be a student and a lecturer. A plain foreign key would not prevent that.

**Weak entity.** *Section* receives a short key, `section_id`, because four tables refer to it. Its natural key (course, semester, number) stays unique, so nothing is lost.

**Meetings.** A list of weeks as text, such as `"2,3,4,5"`, breaks first normal form and cannot be checked for clashes. Here each meeting is one row with a date. The procedure `plan_sessions` still accepts a list of weeks, because that is how people plan.

## 4. Choice of the DBMS

| Need of this project | PostgreSQL | MySQL |
|---|---|---|
| "No two rows overlap in time" as a constraint | exclusion constraint | trigger needed |
| Different rows visible to different users | row-level security | views or application code |
| Check at the end of a transaction | deferrable constraints and triggers | not available |

PostgreSQL is free, and its built-in tools cover the three needs that shape this design.

## 5. Normalisation

A relation is in BCNF if the left side of every non-trivial functional dependency is a superkey.

| Relation | Non-trivial dependencies | BCNF |
|---|---|---|
| person | person_id → all; lower(email) → all | yes |
| student | person_id → all; student_code → all | see below |
| course | course_code → all | yes |
| course_component | (course_code, component) → weight | yes |
| semester | semester_code → all | yes |
| section | section_id → all; (course_code, semester_code, section_no) → all | yes |
| class_session | session_id → all; (room, held_on, first_period) → all | yes |
| enrolment | (student_id, section_id) → enrolled_at | yes |
| score | (student_id, section_id, component) → value | yes |
| attendance | (student_id, session_id) → state; **session_id → section_id** | **no** |
| prerequisite, lecturer_specialty | none, all columns are the key | yes |

**The exception, attendance.** `section_id` depends on `session_id`, which is only part of the key. Without the column the table would be in BCNF, but then no foreign key could say "only students enrolled in this section". This is the known limit of BCNF: a decomposition does not always preserve every constraint. Usually, repeated data is dangerous because the copies can differ. Here they cannot: the composite foreign key to `class_session (session_id, section_id)` accepts only the correct section.

**Constant column.** In `student` and `lecturer`, `kind` always has the same value (∅ → kind). In the strict sense this also breaks BCNF. It costs a few bytes and enforces the disjoint specialisation.

**Derived data.** `enrolled_count` can be calculated from `enrolment`. It depends on the key, so it does not affect BCNF, but it is redundant. It is stored because a check constraint can compare it with the capacity. Only a trigger can write it; even administrators have no privilege on that column.

## 6. User groups and permissions

| | Administrator | Lecturer | Student |
|---|---|---|---|
| Catalogue: courses, sections, timetable | read, write | read | read |
| People | all | name and e-mail of lecturers and own students | self, and names of lecturers |
| Enrolment | read, add, remove | read own sections | own: read, add, remove |
| Scores | read | read and write, own sections | read own |
| Attendance | read | read and write, own sections | read own |
| Score history | read | read own sections | – |
| Password hashes | write | – | – |

Administrators deliberately cannot change scores or the history.

# Part 2: Implementation

## 7. Triggers, functions and procedures

| Object | Purpose |
|---|---|
| `course_has_weights`, `weights_total_100` | weights add up to 100, checked at commit. They replace `CREATE ASSERTION`, which no major DBMS implements |
| `prerequisite_has_no_cycle` | recursive query before each insert |
| `session_fits`, `new_lecturer_is_free` | dates inside the semester; no clash for the lecturer or for enrolled students |
| `enrolment_is_allowed` | the six enrolment rules, each with its own message |
| `drop_is_allowed`, `section_count` | dropping only in the enrolment period; keeps the derived count |
| `score_is_allowed`, `score_insert_log`, `score_update_log` | grading period, valid component, history |
| `plan_sessions(...)` | procedure: creates the weekly meetings of a section |
| `timetable(from, days)`, `account_for(email)` | functions used by the application |
| `section_result`, `student_summary`, `section_statistics` | views: total, letter, GPA, pass rate |

**The last seat.** Two students who ask for the last seat at the same moment could both read "one seat left". The enrolment trigger locks first the student and then the section, always in this order. Requests wait for each other and cannot deadlock. In a test, twelve connections compete for two seats: exactly two succeed.

## 8. Application architecture

```mermaid
flowchart LR
  B[Browser] --> F[Flask application<br/>login role: sms_app]
  F -->|SET LOCAL ROLE sms_student<br/>app.person_id = 17| P[(PostgreSQL)]
  P --> R[Row-level security]
  P --> T[Triggers and constraints]
```

`sms_app` has no rights of its own. For each request the application opens one transaction, switches to the group of the signed-in person and tells the database who that is. Both settings end with the transaction, so they cannot leak into the next request. If a page forgets a `WHERE` clause, the database still returns only permitted rows.

When a rule is broken, the database reports it, and the page shows the message, for example *CO2013 requires a pass in CO2003.*

**A leak found during testing.** Triggers run *before* row-level security checks a new row. A student could try to enrol somebody else and read from the error message which courses that person had not passed. The trigger now refuses such requests first, and a test covers it.

![Gradebook of a lecturer](screenshots/gradebook.png)
![Results of a student](screenshots/results.png)

## 9. Database or text file?

`bench/file_vs_database.py` causes the same three accidents with a CSV file and with PostgreSQL.

| Accident | CSV file | PostgreSQL | Property |
|---|---|---|---|
| 40 people take the last 20 seats at once | 40 were told yes, 6 are stored | 20 were told yes, 20 are stored | isolation |
| The program dies while moving a student between classes | the student is in no class | still in the first class | atomicity |
| Score 95 for an unknown student | accepted | refused | consistency |

The first result of the file changes from run to run, because it depends on timing: people overwrite each other's work. File locks and temporary files could solve each case, but then one is building a small DBMS.

## 10. Index benchmark

`bench/index_benchmark.py` fills a copy of the schema with 100,400 people, 56,000 class sessions, 1,000,000 enrolments and 2,000,000 scores. Each time is the median of seven runs, with the data in memory and parallel query off.

| Query | Without index | With index | Faster by |
|---|---|---|---|
| Class list of one section | 67.98 ms | 0.15 ms | 450× |
| Dates of one section | 3.89 ms | 0.07 ms | 56× |
| Search a name by its middle (trigram index) | 31.54 ms | 0.71 ms | 45× |
| Timetable of one student | 5.82 ms | 0.21 ms | 28× |
| Sections of one lecturer | 0.31 ms | 0.06 ms | 5× |
| **All final scores** | 231.94 ms | 204.60 ms | **1.1×** |

What the numbers say:

1. **An index helps when a query needs few rows.** The class list needs 250 of a million rows.
2. **It does not help when a query needs half of the table.** The index on `score (component)` saves 12% and takes 13 MB. It is *not* part of the schema.
3. **The primary key is not enough.** `(student_id, section_id)` serves "sections of a student" but not "students of a section", and PostgreSQL creates no index for a foreign key.
4. **Indexes cost time on writing.** Inserting 50,000 enrolments takes 443 ms with the second index and 308 ms without it. Enrolment is written once and read many times, so this is a good trade.

The trigram index also stays out of the default schema. With a few thousand students, a scan is fast enough.

## 11. Testing

46 tests run against a database that they create themselves:

- **22 tests of rules** in plain SQL, so that the application cannot hide a gap. One of them is the competition for the last seats;
- **15 tests of permissions**, for example that a student cannot read phone numbers, password hashes or other people's scores;
- **9 tests of the web pages**.

## 12. Limits and next steps

- The enrolment period follows the date of the database server.
- The application opens one connection per request. A connection pool would be the first change for heavy use.
- Waiting lists and the exchange of sections between two students are not covered.
