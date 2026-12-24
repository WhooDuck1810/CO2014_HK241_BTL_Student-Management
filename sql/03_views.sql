-- Derived data. security_invoker makes a view obey the row-level security of its reader.

-- One row per enrolment. `total` stays NULL until every component has a score.
CREATE VIEW section_result WITH (security_invoker) AS
SELECT e.student_id, e.section_id, s.course_code, s.semester_code, s.section_no, c.title, c.credits,
       t.total, g.letter, g.points, t.total >= 4 AS passed
FROM enrolment e
JOIN section s USING (section_id)
JOIN course c USING (course_code)
CROSS JOIN LATERAL (
  SELECT CASE WHEN count(v.value) = count(*) THEN round(sum(v.value * k.weight) / 100, 1) END AS total
  FROM course_component k
  LEFT JOIN score v ON v.student_id = e.student_id AND v.section_id = e.section_id AND v.component = k.component
  WHERE k.course_code = s.course_code) t
LEFT JOIN LATERAL (
  SELECT letter, points FROM grade_scale WHERE min_score <= t.total ORDER BY min_score DESC LIMIT 1) g ON true;

-- The best finished attempt of each course counts.
CREATE VIEW student_summary WITH (security_invoker) AS
WITH best AS (
  SELECT DISTINCT ON (student_id, course_code) student_id, credits, points, passed
  FROM section_result WHERE total IS NOT NULL
  ORDER BY student_id, course_code, total DESC)
SELECT s.person_id AS student_id, s.student_code,
       coalesce(sum(b.credits) FILTER (WHERE b.passed), 0) AS credits_earned,
       round(sum(b.credits * b.points) / sum(b.credits), 2) AS gpa
FROM student s LEFT JOIN best b ON b.student_id = s.person_id
GROUP BY s.person_id;

CREATE VIEW section_statistics WITH (security_invoker) AS
SELECT section_id, course_code, semester_code, section_no, title, count(*) AS students, count(total) AS graded,
       round(avg(total), 2) AS average, round(100.0 * count(*) FILTER (WHERE passed) / nullif(count(total), 0), 1) AS pass_rate
FROM section_result
GROUP BY section_id, course_code, semester_code, section_no, title;

CREATE FUNCTION timetable(p_from date, p_days integer DEFAULT 7)
RETURNS TABLE (held_on date, first_period smallint, last_period smallint, room text, course_code text, title text, section_no text, lecturer text)
LANGUAGE sql STABLE AS $$
  SELECT t.held_on, t.first_period, t.last_period, t.room, c.course_code, c.title, s.section_no, p.full_name
  FROM class_session t JOIN section s USING (section_id) JOIN course c USING (course_code) JOIN person p ON p.person_id = s.lecturer_id
  WHERE t.held_on >= p_from AND t.held_on < p_from + p_days
    AND (s.lecturer_id = current_person()
         OR EXISTS (SELECT FROM enrolment e WHERE e.section_id = s.section_id AND e.student_id = current_person()))
  ORDER BY t.held_on, t.first_period
$$;
