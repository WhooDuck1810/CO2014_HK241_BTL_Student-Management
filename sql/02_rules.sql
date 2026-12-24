-- Rules that need more than one row or table. They live in triggers, so they hold for the
-- application, for psql and for every future program.

-- Who is using the database. The application sets app.person_id at the start of a transaction.
CREATE FUNCTION current_person() RETURNS integer LANGUAGE sql STABLE
RETURN nullif(current_setting('app.person_id', true), '')::integer;

-- ---------------------------------------------------------------- Course structure
CREATE FUNCTION check_weights() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  code text := coalesce(NEW.course_code, OLD.course_code);
  total integer;
BEGIN
  IF EXISTS (SELECT FROM course WHERE course_code = code) THEN
    SELECT coalesce(sum(weight), 0) INTO total FROM course_component WHERE course_code = code;
    IF total <> 100 THEN
      RAISE EXCEPTION 'The weights of % add up to %, not 100.', code, total;
    END IF;
  END IF;
  RETURN NULL;
END $$;

-- Deferred to COMMIT, because the weights are inserted one row at a time. Together the two
-- triggers replace the SQL-standard CREATE ASSERTION, which PostgreSQL does not have.
CREATE CONSTRAINT TRIGGER course_has_weights AFTER INSERT ON course
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_weights();
CREATE CONSTRAINT TRIGGER weights_total_100 AFTER INSERT OR UPDATE OR DELETE ON course_component
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_weights();

CREATE FUNCTION check_prerequisite() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  LOCK TABLE prerequisite IN SHARE ROW EXCLUSIVE MODE; -- two half-cycles must not commit together
  IF EXISTS (
    WITH RECURSIVE needed (code) AS (
      SELECT NEW.required_code
      UNION
      SELECT p.required_code FROM prerequisite p JOIN needed n ON p.course_code = n.code)
    SELECT FROM needed WHERE code = NEW.course_code) THEN
    RAISE EXCEPTION '% already depends on %, so it cannot be its prerequisite.', NEW.required_code, NEW.course_code;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER prerequisite_has_no_cycle BEFORE INSERT OR UPDATE ON prerequisite
  FOR EACH ROW EXECUTE FUNCTION check_prerequisite();

-- ---------------------------------------------------------------- Timetable
-- Sessions of other sections at the same time as sessions of the given section.
CREATE FUNCTION clashing_sessions(p_section integer)
RETURNS TABLE (other_section integer, held_on date) LANGUAGE sql STABLE AS $$
  SELECT b.section_id, b.held_on
  FROM class_session a JOIN class_session b ON b.held_on = a.held_on AND b.section_id <> a.section_id
   AND int4range(a.first_period, a.last_period, '[]') && int4range(b.first_period, b.last_period, '[]')
  WHERE a.section_id = p_section
$$;

CREATE FUNCTION check_section_timetable(p_section integer) RETURNS void LANGUAGE plpgsql AS $$
DECLARE
  this section;
  clash record;
BEGIN
  SELECT * INTO this FROM section WHERE section_id = p_section;
  PERFORM FROM lecturer WHERE person_id = this.lecturer_id FOR UPDATE;
  SELECT s.course_code, s.section_no, c.held_on INTO clash
  FROM clashing_sessions(p_section) c JOIN section s ON s.section_id = c.other_section
  WHERE s.lecturer_id = this.lecturer_id LIMIT 1;
  IF FOUND THEN
    RAISE EXCEPTION 'The lecturer already teaches % % on %.', clash.course_code, clash.section_no, clash.held_on;
  END IF;
  IF EXISTS (SELECT FROM clashing_sessions(p_section) c
             JOIN enrolment other ON other.section_id = c.other_section
             JOIN enrolment mine ON mine.section_id = p_section AND mine.student_id = other.student_id) THEN
    RAISE EXCEPTION 'A student of this section has another class at that time.';
  END IF;
END $$;

CREATE FUNCTION check_session() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF NOT EXISTS (SELECT FROM section JOIN semester USING (semester_code)
                 WHERE section_id = NEW.section_id AND NEW.held_on BETWEEN starts_on AND ends_on) THEN
    RAISE EXCEPTION 'The date % is outside the semester.', NEW.held_on;
  END IF;
  PERFORM check_section_timetable(NEW.section_id);
  RETURN NULL;
END $$;
CREATE TRIGGER session_fits AFTER INSERT OR UPDATE ON class_session
  FOR EACH ROW EXECUTE FUNCTION check_session();

CREATE FUNCTION check_new_lecturer() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  PERFORM check_section_timetable(NEW.section_id);
  RETURN NULL;
END $$;
CREATE TRIGGER new_lecturer_is_free AFTER UPDATE OF lecturer_id ON section
  FOR EACH ROW EXECUTE FUNCTION check_new_lecturer();

-- Create the weekly meetings of a section, e.g. CALL plan_sessions(5, 2, 7, 9, 'H1-101', '{1,2,3,5}').
CREATE PROCEDURE plan_sessions(p_section integer, p_weekday integer, p_first integer, p_last integer, p_room text, p_weeks integer[])
LANGUAGE plpgsql AS $$
DECLARE
  monday date;
BEGIN
  SELECT date_trunc('week', starts_on)::date INTO monday FROM section JOIN semester USING (semester_code) WHERE section_id = p_section;
  IF monday IS NULL THEN
    RAISE EXCEPTION 'Section % does not exist.', p_section;
  END IF;
  IF p_weekday NOT BETWEEN 1 AND 7 THEN
    RAISE EXCEPTION 'The weekday must be 1 (Monday) to 7 (Sunday).';
  END IF;
  INSERT INTO class_session (section_id, held_on, first_period, last_period, room)
  SELECT p_section, monday + 7 * (week - 1) + p_weekday - 1, p_first, p_last, p_room
  FROM (SELECT DISTINCT unnest(p_weeks) AS week) w ORDER BY week;
END $$;

-- ---------------------------------------------------------------- Enrolment
CREATE FUNCTION check_enrolment() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  target record;
  missing text;
  clash text;
  credits_now integer;
BEGIN
  -- Row-level security is checked after this trigger. Without this test, a student could try to
  -- enrol somebody else and learn that person's results from the messages below.
  IF current_setting('role') = 'sms_student' AND NEW.student_id IS DISTINCT FROM current_person() THEN
    RAISE insufficient_privilege USING MESSAGE = 'Students can enrol only themselves.';
  END IF;
  -- Lock the student, then the section: simultaneous requests for the same student or the
  -- same last seat wait for each other, always in this order, so they cannot deadlock.
  PERFORM FROM student WHERE person_id = NEW.student_id FOR UPDATE;
  SELECT s.*, c.credits, m.enrol_from, m.enrol_to INTO target
  FROM section s JOIN course c USING (course_code) JOIN semester m USING (semester_code)
  WHERE s.section_id = NEW.section_id FOR UPDATE OF s;

  IF current_date NOT BETWEEN target.enrol_from AND target.enrol_to THEN
    RAISE EXCEPTION 'Enrolment for % is open from % to %.', target.semester_code, target.enrol_from, target.enrol_to;
  END IF;
  IF target.enrolled_count >= target.capacity THEN
    RAISE EXCEPTION '% % is full.', target.course_code, target.section_no;
  END IF;
  IF EXISTS (SELECT FROM enrolment e JOIN section s USING (section_id)
             WHERE e.student_id = NEW.student_id AND s.semester_code = target.semester_code AND s.course_code = target.course_code) THEN
    RAISE EXCEPTION 'Already enrolled in % this semester.', target.course_code;
  END IF;

  SELECT string_agg(p.required_code, ', ' ORDER BY p.required_code) INTO missing
  FROM prerequisite p WHERE p.course_code = target.course_code AND NOT EXISTS (
    SELECT FROM section_result r WHERE r.student_id = NEW.student_id AND r.course_code = p.required_code AND r.passed);
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION '% requires a pass in %.', target.course_code, missing;
  END IF;

  SELECT s.course_code || ' ' || s.section_no INTO clash
  FROM clashing_sessions(NEW.section_id) c JOIN enrolment e ON e.section_id = c.other_section AND e.student_id = NEW.student_id
  JOIN section s ON s.section_id = c.other_section LIMIT 1;
  IF clash IS NOT NULL THEN
    RAISE EXCEPTION 'The timetable clashes with %.', clash;
  END IF;

  SELECT coalesce(sum(c.credits), 0) INTO credits_now
  FROM enrolment e JOIN section s USING (section_id) JOIN course c USING (course_code)
  WHERE e.student_id = NEW.student_id AND s.semester_code = target.semester_code;
  IF credits_now + target.credits > 21 THEN
    RAISE EXCEPTION 'At most 21 credits per semester: % now, % more requested.', credits_now, target.credits;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER enrolment_is_allowed BEFORE INSERT ON enrolment
  FOR EACH ROW EXECUTE FUNCTION check_enrolment();

CREATE FUNCTION check_drop() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF TG_OP = 'UPDATE' THEN
    RAISE EXCEPTION 'Drop the section and enrol in the other one instead.';
  END IF;
  IF NOT EXISTS (SELECT FROM section JOIN semester USING (semester_code)
                 WHERE section_id = OLD.section_id AND current_date BETWEEN enrol_from AND enrol_to) THEN
    RAISE EXCEPTION 'The enrolment period is over.';
  END IF;
  RETURN OLD;
END $$;
CREATE TRIGGER drop_is_allowed BEFORE UPDATE OR DELETE ON enrolment
  FOR EACH ROW EXECUTE FUNCTION check_drop();

CREATE FUNCTION count_enrolled() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  UPDATE section SET enrolled_count = enrolled_count + CASE TG_OP WHEN 'INSERT' THEN 1 ELSE -1 END
  WHERE section_id = coalesce(NEW.section_id, OLD.section_id);
  RETURN NULL;
END $$;
CREATE TRIGGER section_count AFTER INSERT OR DELETE ON enrolment
  FOR EACH ROW EXECUTE FUNCTION count_enrolled();

-- ---------------------------------------------------------------- Scores
CREATE FUNCTION check_score() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  target record;
  changed score := CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
BEGIN
  SELECT s.course_code, m.starts_on, m.grades_due INTO target
  FROM section s JOIN semester m USING (semester_code) WHERE s.section_id = changed.section_id;
  IF current_date NOT BETWEEN target.starts_on AND target.grades_due THEN
    RAISE EXCEPTION 'Scores can be changed from % to %.', target.starts_on, target.grades_due;
  END IF;
  IF TG_OP <> 'DELETE' AND NOT EXISTS (
    SELECT FROM course_component WHERE course_code = target.course_code AND component = NEW.component) THEN
    RAISE EXCEPTION '% has no "%" score.', target.course_code, NEW.component;
  END IF;
  RETURN changed;
END $$;
CREATE TRIGGER score_is_allowed BEFORE INSERT OR UPDATE OR DELETE ON score
  FOR EACH ROW EXECUTE FUNCTION check_score();

CREATE FUNCTION log_score() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  INSERT INTO score_log (changed_by, student_id, section_id, component, old_value, new_value)
  VALUES (current_person(), coalesce(NEW.student_id, OLD.student_id), coalesce(NEW.section_id, OLD.section_id),
          coalesce(NEW.component, OLD.component), OLD.value, NEW.value);
  RETURN NULL;
END $$;
CREATE TRIGGER score_insert_log AFTER INSERT OR DELETE ON score FOR EACH ROW EXECUTE FUNCTION log_score();
CREATE TRIGGER score_update_log AFTER UPDATE ON score FOR EACH ROW
  WHEN (OLD.value IS DISTINCT FROM NEW.value) EXECUTE FUNCTION log_score();
