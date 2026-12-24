-- Three groups of users plus one login for the web application.
-- The application logs in as sms_app, which can do nothing by itself. For each request it
-- switches to the group of the signed-in person: SET LOCAL ROLE sms_student.
DO $$
DECLARE r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['sms_admin', 'sms_lecturer', 'sms_student'] LOOP
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = r) THEN EXECUTE format('CREATE ROLE %I NOLOGIN', r); END IF;
  END LOOP;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'sms_app') THEN CREATE ROLE sms_app LOGIN NOINHERIT; END IF;
END $$;
GRANT sms_admin, sms_lecturer, sms_student TO sms_app;

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL ROUTINES IN SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO sms_admin, sms_lecturer, sms_student, sms_app;

-- Helpers for the policies. SECURITY DEFINER avoids endless recursion between the policies of
-- two tables; each function only answers a yes/no question about the current person.
CREATE FUNCTION teaches(p_section integer) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
RETURN EXISTS (SELECT FROM section WHERE section_id = p_section AND lecturer_id = current_person());
CREATE FUNCTION teaches_student(p_student integer) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
RETURN EXISTS (SELECT FROM enrolment e JOIN section s USING (section_id) WHERE e.student_id = p_student AND s.lecturer_id = current_person());

-- Only the application may read a password hash, and only for one e-mail at a time.
CREATE FUNCTION account_for(p_email text) RETURNS TABLE (person_id integer, kind text, full_name text, password_hash text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT p.person_id, p.kind, p.full_name, a.password_hash FROM person p JOIN account a USING (person_id) WHERE lower(p.email) = lower(p_email)
$$;
REVOKE ALL ON FUNCTION teaches, teaches_student, account_for FROM PUBLIC;
GRANT EXECUTE ON FUNCTION account_for TO sms_app;
GRANT EXECUTE ON FUNCTION current_person, teaches, teaches_student, timetable TO sms_admin, sms_lecturer, sms_student;

-- Public catalogue
GRANT SELECT ON department, course, course_component, prerequisite, semester, section, class_session, grade_scale, lecturer, lecturer_specialty,
  section_result, student_summary, section_statistics TO sms_admin, sms_lecturer, sms_student;

-- Administrators: everything except the derived count, the score history and direct score entry.
GRANT INSERT, UPDATE, DELETE ON department, person, account, student, lecturer, lecturer_specialty, course, course_component,
  prerequisite, semester, class_session TO sms_admin;
GRANT SELECT ON person, account, student, enrolment, score, attendance, score_log TO sms_admin;
GRANT INSERT (course_code, semester_code, section_no, lecturer_id, capacity), UPDATE (lecturer_id, capacity), DELETE ON section TO sms_admin;
GRANT INSERT, DELETE ON enrolment TO sms_admin;
GRANT EXECUTE ON FUNCTION clashing_sessions TO sms_admin;
GRANT EXECUTE ON PROCEDURE plan_sessions TO sms_admin;

-- Lecturers: scores and attendance of their own sections.
GRANT SELECT (person_id, kind, full_name, email) ON person TO sms_lecturer, sms_student;
GRANT SELECT ON student, enrolment, score, attendance, score_log TO sms_lecturer;
GRANT INSERT, DELETE, UPDATE (value) ON score TO sms_lecturer;
GRANT INSERT, UPDATE (state) ON attendance TO sms_lecturer;

-- Students: their own data; they enrol and drop by themselves.
GRANT SELECT ON student, enrolment, score, attendance TO sms_student;
GRANT INSERT (student_id, section_id), DELETE ON enrolment TO sms_student;

ALTER TABLE person ENABLE ROW LEVEL SECURITY;
ALTER TABLE student ENABLE ROW LEVEL SECURITY;
ALTER TABLE enrolment ENABLE ROW LEVEL SECURITY;
ALTER TABLE score ENABLE ROW LEVEL SECURITY;
ALTER TABLE attendance ENABLE ROW LEVEL SECURITY;
ALTER TABLE score_log ENABLE ROW LEVEL SECURITY;

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['person', 'student', 'enrolment', 'score', 'attendance', 'score_log'] LOOP
    EXECUTE format('CREATE POLICY admin_all ON %I TO sms_admin USING (true) WITH CHECK (true)', t);
  END LOOP;
END $$;

CREATE POLICY lecturer_reads ON person FOR SELECT TO sms_lecturer
  USING (kind = 'lecturer' OR person_id = current_person() OR teaches_student(person_id));
CREATE POLICY lecturer_reads ON student FOR SELECT TO sms_lecturer USING (teaches_student(person_id));
CREATE POLICY lecturer_reads ON enrolment FOR SELECT TO sms_lecturer USING (teaches(section_id));
CREATE POLICY lecturer_works ON score TO sms_lecturer USING (teaches(section_id)) WITH CHECK (teaches(section_id));
CREATE POLICY lecturer_works ON attendance TO sms_lecturer USING (teaches(section_id)) WITH CHECK (teaches(section_id));
CREATE POLICY lecturer_reads ON score_log FOR SELECT TO sms_lecturer USING (teaches(section_id));

CREATE POLICY student_reads ON person FOR SELECT TO sms_student USING (kind = 'lecturer' OR person_id = current_person());
CREATE POLICY student_reads ON student FOR SELECT TO sms_student USING (person_id = current_person());
CREATE POLICY student_works ON enrolment TO sms_student USING (student_id = current_person()) WITH CHECK (student_id = current_person());
CREATE POLICY student_reads ON score FOR SELECT TO sms_student USING (student_id = current_person());
CREATE POLICY student_reads ON attendance FOR SELECT TO sms_student USING (student_id = current_person());
