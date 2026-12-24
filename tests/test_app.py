"""The web pages, through the same restricted login the application uses."""
import re


def test_sign_in(browser):
    assert "Wrong e-mail or password" in browser("student1@example.edu", "nope").first
    assert "Wrong e-mail or password" in browser("nobody@example.edu").first
    assert "Week of" in browser("student1@example.edu").first
    assert "Overview" in browser("admin@example.edu").first


def test_pages_are_separated_by_role(browser):
    student, guest = browser("student1@example.edu"), browser()
    for path in ("/admin", "/admin/students", "/teaching", "/teaching/1"):
        assert student.get(path).status_code == 403
        assert guest.get(path).headers["Location"] == "/login"
    assert browser("lecturer2@example.edu").get("/teaching/1").status_code == 404


def test_post_needs_the_token(browser):
    assert browser("admin@example.edu").post("/admin/students", data={"full_name": "X"}).status_code == 400


def test_student_enrols_and_drops(browser, section):
    student, sid = browser("student2@example.edu"), section("MT1003")
    assert "You are enrolled" in student.send(f"/enrol/{sid}")
    assert "Already enrolled in MT1003" in student.send(f"/enrol/{sid}")
    assert "Section dropped" in student.send(f"/enrol/{sid}", action="drop")
    assert "requires a pass in CO2003" in student.send(f"/enrol/{section('CO2013')}")


def test_results_page(browser):
    page = browser("student1@example.edu").get("/results").get_data(as_text=True)
    assert "GPA" in page and "Calculus 1" in page and "In progress" in page


def test_lecturer_enters_scores(browser, owner, section):
    ml = section("CO3117", semester="HK261")
    student = owner.execute("SELECT min(student_id) AS s FROM enrolment WHERE section_id = %s", (ml,)).fetchone()["s"]
    owner.rollback()
    lecturer = browser("lecturer2@example.edu")
    assert "Scores saved" in lecturer.send(f"/teaching/{ml}", **{f"score-{student}-exercise": "8", f"score-{student}-assignment": "9", f"score-{student}-final": "7.5"})
    row = owner.execute("SELECT total, letter FROM section_result WHERE student_id = %s AND section_id = %s", (student, ml)).fetchone()
    assert (float(row["total"]), row["letter"]) == (8.2, "B+")  # 0.8 + 3.6 + 3.75 = 8.15
    who = owner.execute("SELECT p.email FROM score_log l JOIN person p ON p.person_id = l.changed_by ORDER BY log_id DESC LIMIT 1").fetchone()
    assert who["email"] == "lecturer2@example.edu"
    owner.rollback()
    assert "between 0 and 10" in lecturer.send(f"/teaching/{ml}", **{f"score-{student}-final": "11"})
    assert "refused these values" in lecturer.send(f"/teaching/{ml}", **{f"score-{student}-final": "abc"})
    assert "Scores saved" in lecturer.send(f"/teaching/{ml}", **{f"score-{student}-final": ""})


def test_lecturer_marks_attendance(browser, owner, section):
    ml = section("CO3117", semester="HK261")
    lesson = owner.execute("SELECT min(session_id) AS s FROM class_session WHERE section_id = %s", (ml,)).fetchone()["s"]
    student = owner.execute("SELECT min(student_id) AS s FROM enrolment WHERE section_id = %s", (ml,)).fetchone()["s"]
    owner.rollback()
    assert "Attendance saved" in browser("lecturer2@example.edu").send(f"/teaching/{ml}/sessions/{lesson}", **{f"s-{student}": "excused"})
    assert owner.execute("SELECT state FROM attendance WHERE student_id = %s AND session_id = %s", (student, lesson)).fetchone()["state"] == "excused"


def test_admin_adds_a_student_who_can_sign_in(browser):
    admin = browser("admin@example.edu")
    page = admin.send("/admin/students", full_name="<b>Fresh</b>", email="fresh@example.edu", student_code="8800001", dept_code="CSE", intake_year="2026")
    password = re.search(r"shown only once: ([\w-]+)", page).group(1)
    assert "Week of" in browser("fresh@example.edu", password).first
    assert "&lt;b&gt;Fresh" in admin.get("/admin/students?q=8800001").get_data(as_text=True)
    assert "already used" in admin.send("/admin/students", full_name="B", email="other@example.edu", student_code="8800001", dept_code="CSE", intake_year="2026")
    assert "No student matches" in admin.get("/admin/students?q=%25").get_data(as_text=True)


def test_admin_adds_course_and_section(browser):
    admin = browser("admin@example.edu")
    course = {"course_code": "co4001", "title": "New", "credits": "3", "dept_code": "CSE", "midterm": "40", "requires": "CO2013"}
    assert "add up to 90, not 100" in admin.send("/admin/courses", final="50", **course)
    assert "Course added" in admin.send("/admin/courses", final="60", **course)
    lecturer = re.search(r'name="lecturer_id">.*?value="(\d+)"', admin.get("/admin/sections").get_data(as_text=True), re.S).group(1)
    section = {"course_code": "CO4001", "semester_code": "HK262", "section_no": "cc01", "lecturer_id": lecturer, "capacity": "30", "weekday": "2", "first": "3", "last": "4", "weeks": "2,3"}
    assert "room is taken" in admin.send("/admin/sections", room="H1-201", **section)
    assert "Section added" in admin.send("/admin/sections", room="Z-1", **{**section, "weekday": "6"})
