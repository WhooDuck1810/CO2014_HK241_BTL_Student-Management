-- Example queries. Run as the owner:  psql student_management -f sql/examples.sql

\echo 'Students who failed a course and have not passed it since'
SELECT p.full_name, r.course_code, max(r.total) AS best
FROM section_result r JOIN person p ON p.person_id = r.student_id
WHERE r.total IS NOT NULL
GROUP BY p.person_id, r.course_code
HAVING NOT bool_or(r.passed)
ORDER BY best LIMIT 10;

\echo 'Everything that must be passed before CO2013, directly or indirectly'
WITH RECURSIVE needed AS (
  SELECT required_code, 1 AS level FROM prerequisite WHERE course_code = 'CO2013'
  UNION
  SELECT p.required_code, n.level + 1 FROM prerequisite p JOIN needed n ON p.course_code = n.required_code)
SELECT required_code, title, level FROM needed JOIN course ON course_code = required_code ORDER BY level;

\echo 'Top three of every finished section'
SELECT * FROM (
  SELECT r.semester_code, r.course_code, p.full_name, r.total,
         rank() OVER (PARTITION BY r.section_id ORDER BY r.total DESC) AS place
  FROM section_result r JOIN person p ON p.person_id = r.student_id WHERE r.total IS NOT NULL) ranked
WHERE place <= 3 ORDER BY semester_code, course_code, place;

\echo 'Attendance and result: does absence go with lower scores?'
SELECT absences, count(*) AS students, round(avg(total), 2) AS average
FROM (SELECT r.total, count(*) FILTER (WHERE a.state = 'absent') AS absences
      FROM section_result r JOIN attendance a USING (student_id, section_id)
      WHERE r.total IS NOT NULL GROUP BY r.student_id, r.section_id, r.total) x
GROUP BY absences ORDER BY absences;

\echo 'Free rooms next Monday, periods 2 to 4'
SELECT DISTINCT room FROM class_session
EXCEPT
SELECT room FROM class_session
WHERE held_on = date_trunc('week', current_date)::date + 7 AND int4range(first_period, last_period, '[]') && int4range(2, 4, '[]');
