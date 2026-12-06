import threading

import pytest

from conftest import flashes, make_client, one, post

# ---------------------------------------------------------------- helpers
def enroll_many(db, course_id, student_ids):
    with db.cursor() as cur:
        for i, sid in enumerate(student_ids, start=1):
            cur.execute("""INSERT INTO enrollment VALUES
                (%s,%s,%s,'2026-09-01',%s,'Enrolled',NULL)""",
                        (course_id * 1000 + i, sid, course_id, i))
    db.commit()


# ---------------------------------------------------------------- access control
class TestAccess:
    def test_anonymous_is_rejected(self, anon):
        assert anon.get("/student/dashboard").status_code == 401
        assert anon.get("/teacher/courses").status_code == 401

    def test_students_cannot_open_teacher_pages(self, student):
        for url in ("/teacher/dashboard", "/teacher/courses", "/teacher/courses/1/students"):
            assert student.get(url).status_code == 403

    def test_teachers_cannot_open_student_pages(self, teacher):
        assert teacher.get("/student/courses").status_code == 403

    def test_teacher_cannot_manage_someone_elses_course(self, other_teacher):
        for url in ("/teacher/courses/1/students", "/teacher/courses/1/modules",
                    "/teacher/courses/1/resources", "/teacher/courses/1/assistants", "/courses/1"):
            assert other_teacher.get(url).status_code == 403
        assert post(other_teacher, "/teacher/courses/1/archive").status_code == 403

    def test_unknown_course_is_404(self, teacher):
        assert teacher.get("/teacher/courses/999/students").status_code == 404

    def test_post_without_csrf_token_is_rejected(self, student):
        r = student.post("/student/courses/1/enroll")
        assert r.status_code == 400

    def test_course_page_requires_enrollment(self, student, db):
        assert student.get("/courses/1").status_code == 403
        enroll_many(db, 1, [101])
        assert student.get("/courses/1").status_code == 200


# ---------------------------------------------------------------- enrollment
class TestEnrollment:
    def test_student_enrolls_and_gets_first_seat(self, student, db):
        r = post(student, "/student/courses/1/enroll")
        assert "You're in" in flashes(r)
        row = one(db, "SELECT seat_number, status, enrollment_date FROM enrollment WHERE student_id=101")
        assert row["seat_number"] == 1 and row["status"] == "Enrolled"

    def test_seats_are_sequential_and_reused(self, db, client_for):
        for sid in (101, 102, 103):
            post(client_for(sid), "/student/courses/1/enroll")
        assert [r["seat_number"] for r in _all(db, "SELECT seat_number FROM enrollment ORDER BY seat_number")] == [1, 2, 3]
        with db.cursor() as cur:
            cur.execute("DELETE FROM enrollment WHERE student_id=102")
        db.commit()
        post(client_for(104), "/student/courses/1/enroll")
        assert one(db, "SELECT seat_number FROM enrollment WHERE student_id=104")["seat_number"] == 2

    def test_cannot_enroll_twice(self, student, db):
        post(student, "/student/courses/1/enroll")
        r = post(student, "/student/courses/1/enroll")
        assert "already enrolled" in flashes(r)
        assert one(db, "SELECT COUNT(*) AS n FROM enrollment")["n"] == 1

    def test_full_course_is_refused(self, db, student):
        enroll_many(db, 1, range(110, 146))                  # 36 students = capacity
        r = post(student, "/student/courses/1/enroll")
        assert "is full" in flashes(r)
        assert one(db, "SELECT COUNT(*) AS n FROM enrollment WHERE student_id=101")["n"] == 0

    def test_catalog_shows_full_course_without_enroll_button(self, db, student):
        enroll_many(db, 1, range(110, 146))
        html = student.get("/student/courses").get_data(as_text=True)
        assert "Course full" in html

    def test_archived_course_is_refused_and_hidden(self, db, student):
        db.cursor().execute("UPDATE course SET is_archived=1 WHERE course_id=1"); db.commit()
        assert "archived" in flashes(post(student, "/student/courses/1/enroll"))
        assert "CSC 1401" not in student.get("/student/courses").get_data(as_text=True)

    def test_assistant_cannot_enroll_in_own_course(self, db, student):
        db.cursor().execute("INSERT INTO course_assistant VALUES (1,101,1,'Grader','2026-09-01',NULL)"); db.commit()
        assert "assistant" in flashes(post(student, "/student/courses/1/enroll"))

    def test_last_seat_goes_to_exactly_one_student(self, app, db):
        """Fifteen students race for the final seat; the course lock must let only one win."""
        enroll_many(db, 1, range(101, 136))                  # 35 of 36 seats used
        racers = list(range(136, 151))                       # 15 students
        results = []

        def go(sid):
            c = make_client(app, sid, "student")
            results.append(post(c, "/student/courses/1/enroll"))

        threads = [threading.Thread(target=go, args=(s,)) for s in racers]
        [t.start() for t in threads]; [t.join() for t in threads]
        assert one(db, "SELECT COUNT(*) AS n FROM enrollment")["n"] == 36
        assert one(db, "SELECT COUNT(DISTINCT seat_number) AS n FROM enrollment")["n"] == 36
        assert sum("You're in" in flashes(r) for r in results) == 1
        assert sum("is full" in flashes(r) for r in results) == 14      # everyone else gets a polite "full"
        assert all(r.status_code == 200 for r in results)                # nobody sees a server error


def _all(db, sql, params=()):
    with db.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
    db.commit()
    return rows


# ---------------------------------------------------------------- dashboards + catalog
class TestDashboards:
    def test_student_dashboard_lists_courses_and_upcoming_work(self, db, student):
        enroll_many(db, 1, [101])
        with db.cursor() as cur:
            cur.execute("""INSERT INTO assignment VALUES
              (1,1,'Quiz 1','x','2099-01-01 23:59:00.000000',20,'Quiz','Published'),
              (2,1,'Old one','x','2020-01-01 23:59:00.000000',20,'Quiz','Published'),
              (3,1,'Draft one','x','2099-02-01 23:59:00.000000',20,'Quiz','Closed')""")
        db.commit()
        html = student.get("/student/dashboard").get_data(as_text=True)
        assert "Computer Programming" in html and "Quiz 1" in html
        assert "Old one" not in html and "Draft one" not in html

    def test_submitted_work_is_not_listed_as_upcoming(self, db, student):
        enroll_many(db, 1, [101])
        with db.cursor() as cur:
            cur.execute("INSERT INTO assignment VALUES (1,1,'Quiz 1','x','2099-01-01 23:59:00.000000',20,'Quiz','Published')")
            cur.execute("INSERT INTO submission VALUES (1,1001,1,'2026-10-01 10:00:00.000000','Submitted',NULL,NULL)")
        db.commit()
        assert "Quiz 1" not in student.get("/student/dashboard").get_data(as_text=True)

    def test_teacher_dashboard_counts(self, db, teacher):
        enroll_many(db, 1, [101, 102, 103])
        html = teacher.get("/teacher/dashboard").get_data(as_text=True)
        assert "Computer Programming" in html and "Data Structures" not in html
        assert "3/36" in html

    def test_catalog_search_and_semester_filter(self, student):
        assert "Data Structures" in student.get("/student/courses?q=Data").get_data(as_text=True)
        html = student.get("/student/courses?q=Computer").get_data(as_text=True)
        assert "Computer Programming" in html and "Data Structures" not in html
        assert "No courses match" in student.get("/student/courses?semester=Spring").get_data(as_text=True)


# ---------------------------------------------------------------- offerings
class TestOfferings:
    form = dict(code="CSC 2302", semester="Spring", year="2027", section="01", capacity="40")

    def test_create_offering(self, teacher, db):
        r = post(teacher, "/teacher/courses/create", **self.form)
        assert "now open" in flashes(r)
        row = one(db, "SELECT teacher_id, is_archived, capacity FROM course WHERE semester='Spring'")
        assert row == {"teacher_id": 1, "is_archived": 0, "capacity": 40}

    @pytest.mark.parametrize("capacity", ["35", "46", "abc", ""])
    def test_capacity_must_be_36_to_45(self, teacher, db, capacity):
        r = post(teacher, "/teacher/courses/create", **{**self.form, "capacity": capacity})
        assert "Capacity must be" in flashes(r) or "whole number" in flashes(r)
        assert one(db, "SELECT COUNT(*) AS n FROM course")["n"] == 2

    def test_duplicate_offering_rejected(self, teacher, db):
        r = post(teacher, "/teacher/courses/create",
                 code="CSC 1401", semester="Fall", year="2026", section="01", capacity="40")
        assert "already has a section" in flashes(r)

    def test_unknown_catalog_code_rejected(self, teacher):
        assert "choose a course from the catalog" in flashes(post(teacher, "/teacher/courses/create", **{**self.form, "code": "XXX 999"}))

    def test_bad_section_rejected(self, teacher):
        assert "section must be" in flashes(post(teacher, "/teacher/courses/create", **{**self.form, "section": "a b!"}))

    def test_edit_offering(self, teacher, db):
        r = post(teacher, "/teacher/courses/1/edit", semester="Fall", year="2026", section="02", capacity="44")
        assert "saved" in flashes(r)
        assert one(db, "SELECT section, capacity FROM course WHERE course_id=1") == {"section": "02", "capacity": 44}

    def test_cannot_shrink_below_enrolled_or_highest_seat(self, teacher, db):
        enroll_many(db, 1, range(101, 141))                    # 40 students, seats 1..40
        r = post(teacher, "/teacher/courses/1/edit", semester="Fall", year="2026", section="01", capacity="38")
        assert "can't go below 40" in flashes(r)
        assert one(db, "SELECT capacity FROM course WHERE course_id=1")["capacity"] == 36

    def test_archive_and_restore(self, teacher, db):
        post(teacher, "/teacher/courses/1/archive", action="archive")
        assert one(db, "SELECT is_archived FROM course WHERE course_id=1")["is_archived"] == 1
        post(teacher, "/teacher/courses/1/archive", action="restore")
        assert one(db, "SELECT is_archived FROM course WHERE course_id=1")["is_archived"] == 0

    def test_enrolled_students_keep_access_after_archive(self, teacher, student, db):
        enroll_many(db, 1, [101])
        post(teacher, "/teacher/courses/1/archive", action="archive")
        assert student.get("/courses/1").status_code == 200

    def test_ids_do_not_collide(self, teacher, db):
        post(teacher, "/teacher/courses/create", **self.form)
        post(teacher, "/teacher/courses/create", **{**self.form, "section": "02"})
        assert [r["course_id"] for r in _all(db, "SELECT course_id FROM course ORDER BY 1")] == [1, 2, 3, 4]


# ---------------------------------------------------------------- roster
class TestRoster:
    def test_roster_shows_students_in_seat_order(self, teacher, db):
        enroll_many(db, 1, [105, 101])
        html = teacher.get("/teacher/courses/1/students").get_data(as_text=True)
        assert html.index("Student105") < html.index("Student101")

    def test_search_roster(self, teacher, db):
        enroll_many(db, 1, [105, 101])
        html = teacher.get("/teacher/courses/1/students?q=S00101").get_data(as_text=True)
        assert "Student101" in html and "Student105" not in html

    def test_update_status_and_grade(self, teacher, db):
        enroll_many(db, 1, [101])
        post(teacher, "/teacher/courses/1/students/1001/update", status="Completed", final_grade="87.5")
        row = one(db, "SELECT status, final_grade FROM enrollment WHERE enrollment_id=1001")
        assert row["status"] == "Completed" and float(row["final_grade"]) == 87.5

    @pytest.mark.parametrize("grade", ["101", "-1", "abc", "9.999"])
    def test_bad_grade_rejected(self, teacher, db, grade):
        enroll_many(db, 1, [101])
        post(teacher, "/teacher/courses/1/students/1001/update", status="Enrolled", final_grade=grade)
        assert one(db, "SELECT final_grade FROM enrollment WHERE enrollment_id=1001")["final_grade"] is None

    def test_blank_grade_clears_it(self, teacher, db):
        enroll_many(db, 1, [101])
        post(teacher, "/teacher/courses/1/students/1001/update", status="Enrolled", final_grade="50")
        post(teacher, "/teacher/courses/1/students/1001/update", status="Enrolled", final_grade="")
        assert one(db, "SELECT final_grade FROM enrollment WHERE enrollment_id=1001")["final_grade"] is None

    def test_cannot_touch_enrollment_of_another_course(self, teacher, db):
        enroll_many(db, 2, [101])
        assert post(teacher, "/teacher/courses/1/students/2001/update", status="Completed", final_grade="").status_code == 404
        assert post(teacher, "/teacher/courses/1/students/2001/remove").status_code == 404

    def test_remove_frees_the_seat(self, teacher, db):
        enroll_many(db, 1, [101, 102])
        post(teacher, "/teacher/courses/1/students/1001/remove")
        assert [r["student_id"] for r in _all(db, "SELECT student_id FROM enrollment")] == [102]

    def test_cannot_remove_student_with_submissions(self, teacher, db):
        enroll_many(db, 1, [101])
        with db.cursor() as cur:
            cur.execute("INSERT INTO assignment VALUES (1,1,'Q','x','2099-01-01 23:59:00.000000',20,'Quiz','Published')")
            cur.execute("INSERT INTO submission VALUES (1,1001,1,'2026-10-01 10:00:00.000000','Submitted',NULL,NULL)")
        db.commit()
        r = post(teacher, "/teacher/courses/1/students/1001/remove")
        assert "can't be removed" in flashes(r)
        assert one(db, "SELECT COUNT(*) AS n FROM enrollment")["n"] == 1


# ---------------------------------------------------------------- assistants
class TestAssistants:
    appoint = dict(student_id="110", job_type="Teaching Assistant", start_date="2026-09-08", end_date="")

    def test_search_finds_only_eligible_students(self, teacher, db):
        enroll_many(db, 1, [110])
        html = teacher.get("/teacher/courses/1/assistants?q=Student11").get_data(as_text=True)
        assert "Student111" in html and "Student110" not in html

    def test_appoint_update_remove(self, teacher, db):
        r = post(teacher, "/teacher/courses/1/assistants/appoint", **self.appoint)
        assert "is now a Teaching Assistant" in flashes(r)
        row = one(db, "SELECT assistant_id, end_date FROM course_assistant WHERE student_id=110")
        assert row["end_date"] is None
        post(teacher, f"/teacher/courses/1/assistants/{row['assistant_id']}/update",
             job_type="Grader", start_date="2026-09-08", end_date="2026-12-18")
        row = one(db, "SELECT job_type, end_date::text AS e FROM course_assistant WHERE student_id=110")
        assert row == {"job_type": "Grader", "e": "2026-12-18"}
        post(teacher, "/teacher/courses/1/assistants/1/remove")
        assert one(db, "SELECT COUNT(*) AS n FROM course_assistant")["n"] == 0

    def test_enrolled_student_cannot_be_appointed(self, teacher, db):
        enroll_many(db, 1, [110])
        assert "can't also be its assistant" in flashes(post(teacher, "/teacher/courses/1/assistants/appoint", **self.appoint))

    def test_no_duplicate_appointment(self, teacher):
        post(teacher, "/teacher/courses/1/assistants/appoint", **self.appoint)
        assert "already an assistant" in flashes(post(teacher, "/teacher/courses/1/assistants/appoint", **self.appoint))

    def test_end_before_start_rejected(self, teacher, db):
        r = post(teacher, "/teacher/courses/1/assistants/appoint", **{**self.appoint, "end_date": "2026-01-01"})
        assert "end date can't be before" in flashes(r)
        assert one(db, "SELECT COUNT(*) AS n FROM course_assistant")["n"] == 0

    def test_invalid_role_or_student_rejected(self, teacher, db):
        assert "valid role" in flashes(post(teacher, "/teacher/courses/1/assistants/appoint", **{**self.appoint, "job_type": "Boss"}))
        assert "could not be found" in flashes(post(teacher, "/teacher/courses/1/assistants/appoint", **{**self.appoint, "student_id": "1"}))  # a teacher id

    def test_assistant_can_open_course_page(self, teacher, db, client_for):
        post(teacher, "/teacher/courses/1/assistants/appoint", **self.appoint)
        assert client_for(110).get("/courses/1").status_code == 200

    def test_status_labels(self, teacher):
        post(teacher, "/teacher/courses/1/assistants/appoint", **{**self.appoint, "start_date": "2099-01-01"})
        assert "Scheduled" in teacher.get("/teacher/courses/1/assistants").get_data(as_text=True)


# ---------------------------------------------------------------- modules + resources
class TestModulesAndResources:
    res = dict(title="Lecture 1", type="pdf", content="https://example.com/l1.pdf", description="", module_id="")

    def test_module_crud(self, teacher, db):
        post(teacher, "/teacher/courses/1/modules/create", title="Week 1")
        mid = one(db, "SELECT module_id FROM module")["module_id"]
        post(teacher, f"/teacher/courses/1/modules/{mid}/update", title="Week 1 - Basics")
        assert one(db, "SELECT title FROM module")["title"] == "Week 1 - Basics"
        post(teacher, f"/teacher/courses/1/modules/{mid}/delete")
        assert one(db, "SELECT COUNT(*) AS n FROM module")["n"] == 0

    def test_module_title_required_and_limited(self, teacher, db):
        post(teacher, "/teacher/courses/1/modules/create", title="   ")
        post(teacher, "/teacher/courses/1/modules/create", title="x" * 101)
        assert one(db, "SELECT COUNT(*) AS n FROM module")["n"] == 0

    def test_resource_added_into_module(self, teacher, db):
        post(teacher, "/teacher/courses/1/modules/create", title="Week 1")
        mid = one(db, "SELECT module_id FROM module")["module_id"]
        post(teacher, "/teacher/courses/1/resources/create", **{**self.res, "module_id": str(mid)})
        row = one(db, "SELECT r.upload_date = CURRENT_DATE AS today, mr.module_id FROM resource r JOIN module_resource mr USING(resource_id)")
        assert row["module_id"] == mid and row["today"]

    def test_resource_can_be_moved_and_unplaced(self, teacher, db):
        post(teacher, "/teacher/courses/1/modules/create", title="A")
        post(teacher, "/teacher/courses/1/modules/create", title="B")
        a, b = [r["module_id"] for r in _all(db, "SELECT module_id FROM module ORDER BY 1")]
        post(teacher, "/teacher/courses/1/resources/create", **{**self.res, "module_id": str(a)})
        rid = one(db, "SELECT resource_id FROM resource")["resource_id"]
        post(teacher, f"/teacher/courses/1/resources/{rid}/update", **{**self.res, "module_id": str(b)})
        assert one(db, "SELECT module_id FROM module_resource")["module_id"] == b
        post(teacher, f"/teacher/courses/1/resources/{rid}/update", **{**self.res, "module_id": ""})
        assert one(db, "SELECT COUNT(*) AS n FROM module_resource")["n"] == 0

    def test_module_from_another_course_rejected(self, teacher, other_teacher, db):
        post(other_teacher, "/teacher/courses/2/modules/create", title="Not yours")
        foreign = one(db, "SELECT module_id FROM module")["module_id"]
        r = post(teacher, "/teacher/courses/1/resources/create", **{**self.res, "module_id": str(foreign)})
        assert "doesn't belong to this course" in flashes(r)
        assert one(db, "SELECT COUNT(*) AS n FROM resource")["n"] == 0      # whole request rolled back

    @pytest.mark.parametrize("bad", ["javascript:alert(1)", "ftp://x.org/f", "not a url", "", "https://" + "a" * 1000 + ".com"])
    def test_only_web_links_allowed(self, teacher, db, bad):
        post(teacher, "/teacher/courses/1/resources/create", **{**self.res, "content": bad})
        assert one(db, "SELECT COUNT(*) AS n FROM resource")["n"] == 0

    def test_invalid_type_rejected(self, teacher, db):
        post(teacher, "/teacher/courses/1/resources/create", **{**self.res, "type": "exe"})
        assert one(db, "SELECT COUNT(*) AS n FROM resource")["n"] == 0

    def test_deleting_module_keeps_its_resources(self, teacher, db):
        post(teacher, "/teacher/courses/1/modules/create", title="A")
        mid = one(db, "SELECT module_id FROM module")["module_id"]
        post(teacher, "/teacher/courses/1/resources/create", **{**self.res, "module_id": str(mid)})
        post(teacher, f"/teacher/courses/1/modules/{mid}/delete")
        assert one(db, "SELECT COUNT(*) AS n FROM resource")["n"] == 1
        assert one(db, "SELECT COUNT(*) AS n FROM module_resource")["n"] == 0

    def test_delete_resource(self, teacher, db):
        post(teacher, "/teacher/courses/1/resources/create", **self.res)
        rid = one(db, "SELECT resource_id FROM resource")["resource_id"]
        post(teacher, f"/teacher/courses/1/resources/{rid}/delete")
        assert one(db, "SELECT COUNT(*) AS n FROM resource")["n"] == 0

    def test_student_sees_resources_by_module_and_assignments(self, teacher, student, db):
        enroll_many(db, 1, [101])
        post(teacher, "/teacher/courses/1/modules/create", title="Week 1")
        mid = one(db, "SELECT module_id FROM module")["module_id"]
        post(teacher, "/teacher/courses/1/resources/create", **{**self.res, "module_id": str(mid)})
        post(teacher, "/teacher/courses/1/resources/create", **{**self.res, "title": "Loose notes"})
        with db.cursor() as cur:
            cur.execute("INSERT INTO assignment VALUES (1,1,'HW1','x','2099-01-01 23:59:00.000000',20,'Homework','Published')")
            cur.execute("INSERT INTO assignment VALUES (2,1,'Secret draft','x','2099-01-01 23:59:00.000000',20,'Homework','Draft')")
            cur.execute("INSERT INTO module_assignment VALUES (1,%s)", (mid,))
        db.commit()
        html = student.get("/courses/1").get_data(as_text=True)
        assert "1. Week 1" in html and "Lecture 1" in html and "Loose notes" in html
        assert "HW1" in html and "Secret draft" not in html
        assert "Secret draft" in teacher.get("/courses/1").get_data(as_text=True)

    def test_resource_titles_are_html_escaped(self, teacher, student, db):
        enroll_many(db, 1, [101])
        post(teacher, "/teacher/courses/1/resources/create", **{**self.res, "title": "<script>alert(1)</script>"})
        html = student.get("/courses/1").get_data(as_text=True)
        assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html
