"""Web application. The rules are in the database; this file only asks and shows."""
from __future__ import annotations

import datetime as dt
import os
import secrets
from contextlib import contextmanager
from functools import wraps

import psycopg
from flask import Flask, abort, flash, redirect, render_template, request, session, url_for
from psycopg.rows import dict_row
from werkzeug.security import check_password_hash, generate_password_hash

ROLES = {"staff": "sms_admin", "lecturer": "sms_lecturer", "student": "sms_student"}
HOME = {"staff": "admin_home", "lecturer": "teaching", "student": "timetable"}
MESSAGES = {  # constraint name -> text for people
    "person_email_key": "This e-mail is already used.", "student_student_code_key": "This student code is already used.",
    "section_course_code_semester_code_section_no_key": "This section exists already.", "room_is_free": "The room is taken at that time.",
    "section_seats": "The capacity is smaller than the number of students.", "score_value_check": "A score must be between 0 and 10.",
    "course_pkey": "This course code is already used.", "student_student_code_check": "A student code has seven digits.",
    "person_email_check": "Enter a valid e-mail address.", "course_course_code_check": "A course code looks like CO2013.",
    "section_section_no_check": "A section number looks like CC01.", "score_student_id_section_id_fkey": "This student is not enrolled in the section.",
    "attendance_student_id_section_id_fkey": "This student is not enrolled in the section.",
}
# A valid hash of a random password: unknown e-mails take as long to reject as wrong passwords.
DUMMY_HASH = generate_password_hash(secrets.token_hex(16))


def create_app(database_url: str | None = None) -> Flask:
    app = Flask(__name__)
    app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
    app.config.update(SESSION_COOKIE_SAMESITE="Lax", MAX_CONTENT_LENGTH=1_000_000,
                      DATABASE_URL=database_url or os.environ.get("DATABASE_URL", "postgresql://sms_app:app-local-only@127.0.0.1:5432/student_management"))

    @contextmanager
    def database():
        """One transaction as the signed-in person. SET LOCAL ends with the transaction."""
        with psycopg.connect(app.config["DATABASE_URL"], row_factory=dict_row) as conn:
            if "person" in session:
                conn.execute(f"SET LOCAL ROLE {ROLES[session['kind']]}")
                conn.execute("SELECT set_config('app.person_id', %s, true)", (str(session["person"]),))
            yield conn

    def rows(query, *params):
        with database() as conn:
            return conn.execute(query, params).fetchall()

    def change(work, success):
        """Run a change; a broken rule becomes a message instead of an error page."""
        try:
            with database() as conn:
                work(conn)
        except psycopg.Error as error:
            known = MESSAGES.get(error.diag.constraint_name or "")
            if isinstance(error, psycopg.errors.RaiseException):
                known = error.diag.message_primary
            elif isinstance(error, (psycopg.errors.ForeignKeyViolation, psycopg.errors.CheckViolation, psycopg.errors.DataError)):
                known = known or "The database refused these values. Check the form."
            if known is None:
                raise
            flash(known, "error")
            return False
        flash(success)
        return True

    def page(kind):
        def wrap(view):
            @wraps(view)
            def inner(*args, **kwargs):
                if "person" not in session:
                    return redirect(url_for("login"))
                if session["kind"] != kind:
                    abort(403)
                return view(*args, **kwargs)
            return inner
        return wrap

    @app.before_request
    def protect_forms():
        session.setdefault("token", secrets.token_hex(16))
        if request.method == "POST" and not secrets.compare_digest(session["token"], request.form.get("_token", "")):
            abort(400, "The form has expired. Reload the page and try again.")

    @app.after_request
    def headers(response):
        response.headers["Content-Security-Policy"] = "default-src 'self'; form-action 'self'; frame-ancestors 'none'"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    def failed(error):
        return render_template("error.html", title=f"Error {error.code}", message=error.description), error.code

    # ------------------------------------------------------------ Accounts
    @app.get("/")
    def home():
        return redirect(url_for(HOME[session["kind"]] if "person" in session else "login"))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            session.pop("person", None)
            found = rows("SELECT * FROM account_for(%s)", request.form.get("email", "").strip())
            if check_password_hash(found[0]["password_hash"] if found else DUMMY_HASH, request.form.get("password", "")) and found:
                session.clear()
                session.update(person=found[0]["person_id"], kind=found[0]["kind"], name=found[0]["full_name"])
                return redirect(url_for("home"))
            flash("Wrong e-mail or password.", "error")
        return render_template("login.html", title="Sign in")

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    # ------------------------------------------------------------ Students
    @app.get("/timetable")
    def timetable():
        if session.get("kind") not in ("student", "lecturer"):
            return redirect(url_for("home"))
        try:
            start = dt.date.fromisoformat(request.args.get("week", ""))
        except ValueError:
            start = dt.date.today()
        start -= dt.timedelta(days=start.weekday())
        lessons = rows("SELECT * FROM timetable(%s)", start)
        days = [(start + dt.timedelta(days=i), [x for x in lessons if x["held_on"] == start + dt.timedelta(days=i)]) for i in range(7)]
        days = [d for i, d in enumerate(days) if d[1] or i < 5]  # weekends only when there is a class
        return render_template("timetable.html", title="Timetable", days=days, before=start - dt.timedelta(7), after=start + dt.timedelta(7))

    @app.get("/enrol")
    @page("student")
    def enrol():
        return render_template("enrol.html", title="Enrolment", sections=rows("""
            SELECT s.*, c.title, c.credits, p.full_name AS lecturer, m.enrol_to, e.student_id IS NOT NULL AS mine,
                   (SELECT string_agg(required_code, ', ' ORDER BY required_code) FROM prerequisite q WHERE q.course_code = s.course_code) AS requires,
                   (SELECT string_agg(DISTINCT to_char(held_on, 'Dy') || ' ' || first_period || '-' || last_period || ' ' || room, ', ')
                    FROM class_session t WHERE t.section_id = s.section_id) AS meets
            FROM section s JOIN course c USING (course_code) JOIN semester m USING (semester_code) JOIN person p ON p.person_id = s.lecturer_id
            LEFT JOIN enrolment e ON e.section_id = s.section_id AND e.student_id = current_person()
            WHERE current_date BETWEEN m.enrol_from AND m.enrol_to ORDER BY s.course_code, s.section_no"""))

    @app.post("/enrol/<int:section>")
    @page("student")
    def enrol_change(section):
        if request.form.get("action") == "drop":
            change(lambda c: c.execute("DELETE FROM enrolment WHERE student_id = current_person() AND section_id = %s", (section,)), "Section dropped.")
        else:
            change(lambda c: c.execute("INSERT INTO enrolment (student_id, section_id) VALUES (current_person(), %s)", (section,)), "You are enrolled.")
        return redirect(url_for("enrol"))

    @app.get("/results")
    @page("student")
    def results():
        return render_template("results.html", title="Results", summary=rows("SELECT * FROM student_summary")[0], results=rows("""
            SELECT r.*, (SELECT string_agg(component || ' ' || value, ', ' ORDER BY component) FROM score s
                         WHERE s.student_id = r.student_id AND s.section_id = r.section_id) AS parts
            FROM section_result r ORDER BY semester_code DESC, course_code"""))

    # ------------------------------------------------------------ Lecturers
    @app.get("/teaching")
    @page("lecturer")
    def teaching():
        return render_template("teaching.html", title="My sections", sections=rows("""
            SELECT s.*, c.title, t.graded, t.average, t.pass_rate FROM section s JOIN course c USING (course_code)
            LEFT JOIN section_statistics t USING (section_id) WHERE s.lecturer_id = current_person() ORDER BY s.semester_code DESC, s.course_code, s.section_no"""))

    def own_section(section):
        found = rows("SELECT s.*, c.title FROM section s JOIN course c USING (course_code) WHERE section_id = %s AND lecturer_id = current_person()", section)
        return found[0] if found else abort(404)

    @app.route("/teaching/<int:section>", methods=["GET", "POST"])
    @page("lecturer")
    def gradebook(section):
        info = own_section(section)
        components = [r["component"] for r in rows(
            "SELECT component FROM course_component WHERE course_code = %s ORDER BY array_position(ARRAY['exercise','assignment','midterm','final'], component)", info["course_code"])]
        if request.method == "POST":
            def save(conn):
                old = {(r["student_id"], r["component"]): r["value"] for r in conn.execute("SELECT * FROM score WHERE section_id = %s", (section,))}
                for key, text in request.form.items():
                    parts = key.split("-")
                    if parts[0] != "score" or len(parts) != 3 or not parts[1].isdigit():
                        continue
                    student, component, text = int(parts[1]), parts[2], text.strip()
                    if text == "":
                        if (student, component) in old:
                            conn.execute("DELETE FROM score WHERE student_id = %s AND section_id = %s AND component = %s", (student, section, component))
                    else:
                        conn.execute("""INSERT INTO score (student_id, section_id, component, value) VALUES (%s, %s, %s, %s::text::numeric)
                                        ON CONFLICT (student_id, section_id, component) DO UPDATE SET value = EXCLUDED.value
                                        WHERE score.value IS DISTINCT FROM EXCLUDED.value""", (student, section, component, text))
            change(save, "Scores saved.")
            return redirect(url_for("gradebook", section=section))
        return render_template("gradebook.html", title=f"{info['course_code']} {info['section_no']}", info=info, components=components, students=rows("""
            SELECT r.student_id, s.student_code, p.full_name, r.total, r.letter,
                   coalesce((SELECT jsonb_object_agg(component, value) FROM score v WHERE v.student_id = r.student_id AND v.section_id = r.section_id), '{}') AS scores,
                   (SELECT count(*) FROM attendance a WHERE a.student_id = r.student_id AND a.section_id = r.section_id AND state = 'absent') AS absences
            FROM section_result r JOIN student s ON s.person_id = r.student_id JOIN person p ON p.person_id = r.student_id
            WHERE r.section_id = %s ORDER BY s.student_code""", section),
            sessions=rows("SELECT * FROM class_session WHERE section_id = %s ORDER BY held_on", section))

    @app.route("/teaching/<int:section>/sessions/<int:lesson>", methods=["GET", "POST"])
    @page("lecturer")
    def attendance(section, lesson):
        info = own_section(section)
        found = rows("SELECT * FROM class_session WHERE session_id = %s AND section_id = %s", lesson, section) or abort(404)
        if request.method == "POST":
            marks = [(int(k[2:]), lesson, section, v) for k, v in request.form.items() if k.startswith("s-") and k[2:].isdigit()]
            change(lambda c: c.cursor().executemany("""INSERT INTO attendance VALUES (%s, %s, %s, %s)
                   ON CONFLICT (student_id, session_id) DO UPDATE SET state = EXCLUDED.state""", marks), "Attendance saved.")
            return redirect(url_for("gradebook", section=section))
        return render_template("attendance.html", title="Attendance", info=info, lesson=found[0], students=rows("""
            SELECT e.student_id, s.student_code, p.full_name, a.state FROM enrolment e JOIN student s ON s.person_id = e.student_id
            JOIN person p ON p.person_id = e.student_id LEFT JOIN attendance a ON a.student_id = e.student_id AND a.session_id = %s
            WHERE e.section_id = %s ORDER BY s.student_code""", lesson, section))

    # ------------------------------------------------------------ Administrators
    @app.get("/admin")
    @page("staff")
    def admin_home():
        return render_template("admin_home.html", title="Overview",
                               counts=rows("SELECT (SELECT count(*) FROM student) AS students, (SELECT count(*) FROM lecturer) AS lecturers, "
                                           "(SELECT count(*) FROM course) AS courses, (SELECT count(*) FROM section) AS sections")[0],
                               sections=rows("SELECT * FROM section_statistics WHERE graded > 0 ORDER BY pass_rate, course_code"))

    @app.route("/admin/students", methods=["GET", "POST"])
    @page("staff")
    def admin_students():
        f = request.form
        if request.method == "POST":
            password = secrets.token_urlsafe(9)

            def add(conn):
                person = conn.execute("INSERT INTO person (kind, full_name, email) VALUES ('student', %s, %s) RETURNING person_id",
                                      (f.get("full_name", "").strip(), f.get("email", "").strip())).fetchone()["person_id"]
                conn.execute("INSERT INTO student (person_id, student_code, dept_code, intake_year) VALUES (%s, %s, %s, %s::text::smallint)",
                             (person, f.get("student_code", "").strip(), f.get("dept_code"), f.get("intake_year")))
                conn.execute("INSERT INTO account VALUES (%s, %s)", (person, generate_password_hash(password)))
            if change(add, "Student added."):
                flash(f"First password, shown only once: {password}")
            return redirect(url_for("admin_students"))
        search, number = request.args.get("q", "").strip(), max(1, request.args.get("page", 1, int))
        pattern = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        found = rows("""SELECT s.*, p.full_name, p.email, t.credits_earned, t.gpa, count(*) OVER () AS total
                        FROM student s JOIN person p USING (person_id) JOIN student_summary t ON t.student_id = s.person_id
                        WHERE s.student_code LIKE %s OR p.full_name ILIKE %s ORDER BY s.student_code LIMIT 20 OFFSET %s""", pattern, pattern, 20 * (number - 1))
        return render_template("admin_students.html", title="Students", students=found, q=search, number=number,
                               pages=-(-found[0]["total"] // 20) if found else 1, departments=rows("SELECT * FROM department ORDER BY name"), year=dt.date.today().year)

    @app.route("/admin/courses", methods=["GET", "POST"])
    @page("staff")
    def admin_courses():
        f = request.form
        if request.method == "POST":
            def add(conn):
                code = f.get("course_code", "").strip().upper()
                conn.execute("INSERT INTO course VALUES (%s, %s, %s::text::smallint, %s)", (code, f.get("title", "").strip(), f.get("credits"), f.get("dept_code")))
                for part in ("exercise", "assignment", "midterm", "final"):
                    if f.get(part, "0").strip() not in ("", "0"):
                        conn.execute("INSERT INTO course_component VALUES (%s, %s, %s::text::smallint)", (code, part, f[part]))
                for required in f.getlist("requires"):
                    conn.execute("INSERT INTO prerequisite VALUES (%s, %s)", (code, required))
            change(add, "Course added.")
            return redirect(url_for("admin_courses"))
        return render_template("admin_courses.html", title="Courses", departments=rows("SELECT * FROM department ORDER BY name"), courses=rows("""
            SELECT c.*, (SELECT string_agg(component || ' ' || weight || '%%', ', ' ORDER BY weight) FROM course_component k WHERE k.course_code = c.course_code) AS weights,
                   (SELECT string_agg(required_code, ', ') FROM prerequisite p WHERE p.course_code = c.course_code) AS requires FROM course c ORDER BY course_code"""))

    @app.route("/admin/sections", methods=["GET", "POST"])
    @page("staff")
    def admin_sections():
        f = request.form
        if request.method == "POST":
            def add(conn):
                weeks = [int(w) for w in f.get("weeks", "").replace(" ", "").split(",") if w.isdigit()]
                section = conn.execute("""INSERT INTO section (course_code, semester_code, section_no, lecturer_id, capacity)
                                          VALUES (%s, %s, %s, %s::text::int, %s::text::smallint) RETURNING section_id""",
                                       (f.get("course_code"), f.get("semester_code"), f.get("section_no", "").strip().upper(), f.get("lecturer_id"), f.get("capacity"))).fetchone()["section_id"]
                conn.execute("CALL plan_sessions(%s, %s::text::int, %s::text::int, %s::text::int, %s, %s)",
                             (section, f.get("weekday"), f.get("first"), f.get("last"), f.get("room", "").strip(), weeks))
            change(add, "Section added with its class sessions.")
            return redirect(url_for("admin_sections"))
        return render_template("admin_sections.html", title="Sections", sections=rows("""
            SELECT s.*, c.title, p.full_name AS lecturer FROM section s JOIN course c USING (course_code) JOIN person p ON p.person_id = s.lecturer_id
            ORDER BY s.semester_code DESC, s.course_code, s.section_no"""), courses=rows("SELECT course_code, title FROM course ORDER BY 1"),
            semesters=rows("SELECT * FROM semester ORDER BY semester_code DESC"), lecturers=rows("SELECT person_id, full_name FROM person WHERE kind = 'lecturer' ORDER BY 2"))

    return app
