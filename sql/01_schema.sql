-- Tables, keys and row-level constraints. PostgreSQL 16 or newer.
CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TABLE department (
  dept_code text PRIMARY KEY CHECK (dept_code ~ '^[A-Z]{2,6}$'),
  name      text NOT NULL UNIQUE
);

-- Superclass. `kind` makes the specialisation total and disjoint: together with the
-- composite foreign keys below, a person can be a student or a lecturer but never both.
CREATE TABLE person (
  person_id  integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind       text NOT NULL CHECK (kind IN ('student', 'lecturer', 'staff')),
  full_name  text NOT NULL CHECK (length(trim(full_name)) BETWEEN 1 AND 100),
  email      text NOT NULL CHECK (email ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$'),
  phone      text CHECK (phone ~ '^\+?[0-9 ]{8,20}$'),
  birth_date date CHECK (birth_date > '1900-01-01'),
  UNIQUE (person_id, kind)
);
CREATE UNIQUE INDEX person_email_key ON person (lower(email));

CREATE TABLE account (
  person_id     integer PRIMARY KEY REFERENCES person ON DELETE CASCADE,
  password_hash text NOT NULL
);

CREATE TABLE student (
  person_id    integer PRIMARY KEY,
  kind         text NOT NULL DEFAULT 'student' CHECK (kind = 'student'),
  student_code text NOT NULL UNIQUE CHECK (student_code ~ '^[0-9]{7}$'),
  dept_code    text NOT NULL REFERENCES department,
  intake_year  smallint NOT NULL CHECK (intake_year BETWEEN 1957 AND 2100),
  FOREIGN KEY (person_id, kind) REFERENCES person (person_id, kind) ON DELETE CASCADE
);

CREATE TABLE lecturer (
  person_id  integer PRIMARY KEY,
  kind       text NOT NULL DEFAULT 'lecturer' CHECK (kind = 'lecturer'),
  staff_code text NOT NULL UNIQUE,
  dept_code  text NOT NULL REFERENCES department,
  degree     text NOT NULL CHECK (degree IN ('Bachelor', 'Master', 'Doctor')),
  FOREIGN KEY (person_id, kind) REFERENCES person (person_id, kind) ON DELETE CASCADE
);

-- Multivalued attribute of lecturer.
CREATE TABLE lecturer_specialty (
  person_id integer REFERENCES lecturer ON DELETE CASCADE,
  specialty text,
  PRIMARY KEY (person_id, specialty)
);

CREATE TABLE course (
  course_code text PRIMARY KEY CHECK (course_code ~ '^[A-Z]{2}[0-9]{4}$'),
  title       text NOT NULL,
  credits     smallint NOT NULL CHECK (credits BETWEEN 1 AND 10),
  dept_code   text NOT NULL REFERENCES department
);

-- How a course is graded. The weights of one course add up to 100 (see 02_rules.sql).
CREATE TABLE course_component (
  course_code text REFERENCES course ON DELETE CASCADE,
  component   text CHECK (component IN ('exercise', 'assignment', 'midterm', 'final')),
  weight      smallint NOT NULL CHECK (weight BETWEEN 1 AND 100),
  PRIMARY KEY (course_code, component)
);

-- Recursive relationship course -> course.
CREATE TABLE prerequisite (
  course_code   text REFERENCES course ON DELETE CASCADE,
  required_code text REFERENCES course,
  PRIMARY KEY (course_code, required_code),
  CHECK (course_code <> required_code)
);

CREATE TABLE semester (
  semester_code text PRIMARY KEY CHECK (semester_code ~ '^HK[0-9]{3}$'),
  starts_on     date NOT NULL,
  ends_on       date NOT NULL,
  enrol_from    date NOT NULL,
  enrol_to      date NOT NULL,
  grades_due    date NOT NULL,
  CHECK (starts_on < ends_on AND enrol_from <= enrol_to AND grades_due >= ends_on),
  CONSTRAINT semesters_do_not_overlap EXCLUDE USING gist (daterange(starts_on, ends_on, '[]') WITH &&)
);

-- Weak entity: identified by course + semester + section number. The surrogate key keeps the
-- foreign keys of four child tables short; the natural key stays enforced.
CREATE TABLE section (
  section_id     integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  course_code    text NOT NULL REFERENCES course,
  semester_code  text NOT NULL REFERENCES semester,
  section_no     text NOT NULL CHECK (section_no ~ '^[A-Z]{1,2}[0-9]{2}$'),
  lecturer_id    integer NOT NULL REFERENCES lecturer,
  capacity       smallint NOT NULL CHECK (capacity > 0),
  enrolled_count smallint NOT NULL DEFAULT 0 CHECK (enrolled_count >= 0), -- derived, kept by trigger
  UNIQUE (course_code, semester_code, section_no),
  CONSTRAINT section_seats CHECK (enrolled_count <= capacity)
);

-- One row per real meeting, instead of a text list of week numbers.
CREATE TABLE class_session (
  session_id   integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  section_id   integer NOT NULL REFERENCES section ON DELETE CASCADE,
  held_on      date NOT NULL,
  first_period smallint NOT NULL,
  last_period  smallint NOT NULL,
  room         text NOT NULL,
  CHECK (1 <= first_period AND first_period <= last_period AND last_period <= 16),
  UNIQUE (session_id, section_id),
  CONSTRAINT room_is_free EXCLUDE USING gist
    (room WITH =, held_on WITH =, int4range(first_period, last_period, '[]') WITH &&)
);

CREATE TABLE enrolment (
  student_id  integer REFERENCES student,
  section_id  integer REFERENCES section,
  enrolled_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (student_id, section_id)
);

CREATE TABLE score (
  student_id integer,
  section_id integer,
  component  text,
  value      numeric(4, 2) NOT NULL CHECK (value BETWEEN 0 AND 10),
  PRIMARY KEY (student_id, section_id, component),
  FOREIGN KEY (student_id, section_id) REFERENCES enrolment
);

-- section_id is repeated on purpose: the two foreign keys prove that the student is
-- enrolled in the section that the session belongs to.
CREATE TABLE attendance (
  student_id integer,
  session_id integer,
  section_id integer NOT NULL,
  state      text NOT NULL CHECK (state IN ('present', 'late', 'absent', 'excused')),
  PRIMARY KEY (student_id, session_id),
  FOREIGN KEY (student_id, section_id) REFERENCES enrolment ON DELETE CASCADE,
  FOREIGN KEY (session_id, section_id) REFERENCES class_session (session_id, section_id) ON DELETE CASCADE
);

CREATE TABLE grade_scale (
  letter    text PRIMARY KEY,
  min_score numeric(3, 1) NOT NULL UNIQUE,
  points    numeric(2, 1) NOT NULL CHECK (points BETWEEN 0 AND 4)
);
INSERT INTO grade_scale VALUES ('A', 8.5, 4), ('B+', 8, 3.5), ('B', 7, 3), ('C+', 6.5, 2.5),
  ('C', 5.5, 2), ('D+', 5, 1.5), ('D', 4, 1), ('F', 0, 0);

CREATE TABLE score_log (
  log_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  changed_at timestamptz NOT NULL DEFAULT now(),
  changed_by integer REFERENCES person ON DELETE SET NULL,
  student_id integer NOT NULL,
  section_id integer NOT NULL,
  component  text NOT NULL,
  old_value  numeric(4, 2),
  new_value  numeric(4, 2)
);

-- Foreign keys do not create indexes in PostgreSQL. Each one below serves a query in the
-- application; bench/index_benchmark.py measures them.
CREATE INDEX enrolment_section_idx ON enrolment (section_id);
CREATE INDEX class_session_section_idx ON class_session (section_id, held_on);
CREATE INDEX section_lecturer_idx ON section (lecturer_id, semester_code);
CREATE INDEX attendance_section_idx ON attendance (section_id);
CREATE INDEX score_log_section_idx ON score_log (section_id, student_id);
