"""
Schola - Course management and learning resources   (branch: feature/courses)

One Flask blueprint that covers:
  * course catalog + student / teacher dashboards
  * course offerings (create, edit, archive) with capacity and seat control
  * enrollment, student roster, course assistants
  * modules and learning resources (and their placement in modules)

Tables used: course_catalog, course, enrollment, course_assistant, module,
resource, module_resource.  (assignment / module_assignment / submission are
only READ, to show a student what is due.)

Integration points with the rest of the app (see README.md):
  1. get_db()          - swap for the project's shared connection helper.
  2. session["per_id"], session["role"] ('student' | 'teacher') - set by the
     login feature.  Nothing else from the auth feature is needed.
  3. app.register_blueprint(courses_bp)
"""
import datetime as dt
import os
import re
import secrets
from decimal import Decimal, InvalidOperation
from functools import wraps
from urllib.parse import urlparse

import psycopg2
import psycopg2.extras
from flask import (Blueprint, abort, current_app, flash, g, redirect,
                   render_template, request, session, url_for)

courses_bp = Blueprint("courses", __name__)

# --------------------------------------------------------------------------
# Rules that mirror the CHECK constraints / data conventions in the schema
# --------------------------------------------------------------------------
CAPACITY_MIN, CAPACITY_MAX = 36, 45          # chk_course_capacity
SEMESTERS = ("Fall", "Spring", "Summer")
JOB_TYPES = ("Teaching Assistant", "Lab Assistant", "Grader")
RESOURCE_TYPES = ("pdf", "video", "link", "document")   # chk_resource_type
ENROLLMENT_STATUSES = ("Enrolled", "Completed")
PAGE_SIZE = 24


# --------------------------------------------------------------------------
# Database helpers
# --------------------------------------------------------------------------
def get_db():
    """One connection per request.  Replace with the project's shared helper
    if the team already has one (keep the RealDictCursor)."""
    if "courses_db" not in g:
        dsn = (current_app.config.get("DATABASE_URL")
               or os.environ.get("DATABASE_URL")
               or "dbname=lms")
        g.courses_db = psycopg2.connect(
            dsn, cursor_factory=psycopg2.extras.RealDictCursor)
    return g.courses_db


@courses_bp.teardown_app_request
def _close_db(_exc):
    db = g.pop("courses_db", None)
    if db is not None:
        db.rollback()          # nothing half-finished survives a request
        db.close()


def query(sql, params=()):
    with get_db().cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def query_one(sql, params=()):
    rows = query(sql, params)
    return rows[0] if rows else None


def next_id(cur, table, column):
    """The schema uses plain INT primary keys (no sequences), so new ids are
    MAX+1.  An advisory lock per table keeps two simultaneous requests from
    picking the same id.  If the team moves to IDENTITY columns, delete the
    id handling and let the database assign it."""
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (table,))
    cur.execute(f"SELECT COALESCE(MAX({column}), 0) + 1 AS n FROM {table}")
    return cur.fetchone()["n"]


# --------------------------------------------------------------------------
# Auth glue, CSRF, errors
# --------------------------------------------------------------------------
class FormError(Exception):
    """A friendly, user-facing validation problem."""


@courses_bp.errorhandler(FormError)
def _form_error(err):
    db = g.get("courses_db")
    if db is not None:
        db.rollback()
    flash(str(err), "error")
    return redirect(_back(url_for("courses.home")))


def _back(default):
    """Go back to the page the form came from (same host only)."""
    ref = urlparse(request.referrer or "")
    if ref.netloc == request.host and ref.path:
        return ref.path + (f"?{ref.query}" if ref.query else "")
    return default


@courses_bp.before_request
def _load_user_and_check_csrf():
    g.user = None
    if session.get("per_id") and session.get("role") in ("student", "teacher"):
        row = query_one("SELECT per_fname, per_lname FROM person WHERE per_id=%s",
                        (session["per_id"],))
        if row:
            g.user = {"per_id": session["per_id"], "role": session["role"],
                      "first_name": row["per_fname"],
                      "name": f'{row["per_fname"]} {row["per_lname"]}'}
    if request.method == "POST":
        sent = request.form.get("csrf_token", "")
        token = session.get("_csrf", "")
        if not token or not secrets.compare_digest(token, sent):
            abort(400, "Your session expired. Please go back and try again.")


@courses_bp.app_context_processor
def _template_globals():
    def csrf_token():
        if "_csrf" not in session:
            session["_csrf"] = secrets.token_urlsafe(32)
        return session["_csrf"]
    return {"csrf_token": csrf_token, "user": g.get("user"),
            "SEMESTERS": SEMESTERS, "JOB_TYPES": JOB_TYPES,
            "RESOURCE_TYPES": RESOURCE_TYPES,
            "ENROLLMENT_STATUSES": ENROLLMENT_STATUSES,
            "CAPACITY_MIN": CAPACITY_MIN, "CAPACITY_MAX": CAPACITY_MAX}


def role_required(role):
    def deco(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if g.user is None:
                login = current_app.config.get("LOGIN_ENDPOINT", "auth.login")
                if login in current_app.view_functions:
                    return redirect(url_for(login, next=request.path))
                abort(401)
            if g.user["role"] != role:
                abort(403)
            return view(*args, **kwargs)
        return wrapper
    return deco


def teacher_course(view):
    """Teacher-only route for /teacher/courses/<course_id>/...  Loads the
    course and makes sure it belongs to the signed-in teacher."""
    @wraps(view)
    @role_required("teacher")
    def wrapper(course_id, **kwargs):
        course = fetch_course(course_id)
        if course is None:
            abort(404)
        if course["teacher_id"] != g.user["per_id"]:
            abort(403)
        return view(course, **kwargs)
    return wrapper


# --------------------------------------------------------------------------
# Shared queries / small parsers
# --------------------------------------------------------------------------
COURSE_SELECT = """
    SELECT c.course_id, c.code, cc.title, cc.description, cc.credits,
           c.semester, c.year, c.section, c.capacity, c.is_archived,
           c.teacher_id, p.per_fname || ' ' || p.per_lname AS teacher_name,
           (SELECT COUNT(*) FROM enrollment e
             WHERE e.course_id = c.course_id) AS taken
      FROM course c
      JOIN course_catalog cc ON cc.code = c.code
      JOIN person p          ON p.per_id = c.teacher_id
"""


def fetch_course(course_id):
    return query_one(COURSE_SELECT + " WHERE c.course_id = %s", (course_id,))


def clean_text(name, label, max_len, required=True):
    value = (request.form.get(name) or "").strip()
    if required and not value:
        raise FormError(f"Please fill in the {label}.")
    if len(value) > max_len:
        raise FormError(f"The {label} is too long (maximum {max_len} characters).")
    return value or None


def clean_int(name, label, low, high):
    raw = (request.form.get(name) or "").strip()
    try:
        value = int(raw)
    except ValueError:
        raise FormError(f"{label} must be a whole number.") from None
    if not low <= value <= high:
        raise FormError(f"{label} must be between {low} and {high}.")
    return value


def clean_date(name, label, required=True):
    raw = (request.form.get(name) or "").strip()
    if not raw:
        if required:
            raise FormError(f"Please choose the {label}.")
        return None
    try:
        return dt.date.fromisoformat(raw)
    except ValueError:
        raise FormError(f"The {label} is not a valid date.") from None


def clean_choice(name, label, allowed):
    value = (request.form.get(name) or "").strip()
    if value not in allowed:
        raise FormError(f"Please choose a valid {label}.")
    return value


def clean_url(name, label):
    value = (request.form.get(name) or "").strip()
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise FormError(f"The {label} must be a web address starting with http:// or https://.")
    if len(value) > 1000:
        raise FormError(f"The {label} is too long (maximum 1000 characters).")
    return value


def seats_info(course):
    return {"taken": course["taken"], "left": course["capacity"] - course["taken"]}


# --------------------------------------------------------------------------
# Landing: send people to the right dashboard
# --------------------------------------------------------------------------
@courses_bp.route("/home")
def home():
    if g.user is None:
        abort(401)
    return redirect(url_for("courses.student_dashboard" if g.user["role"] == "student"
                            else "courses.teacher_dashboard"))


# ==========================================================================
# STUDENT SIDE
# ==========================================================================
@courses_bp.route("/student/dashboard")
@role_required("student")
def student_dashboard():
    me = g.user["per_id"]
    enrolled = query("""
        SELECT c.course_id, c.code, cc.title, c.semester, c.year, c.section,
               c.is_archived, e.status, e.seat_number, e.final_grade,
               p.per_fname || ' ' || p.per_lname AS teacher_name,
               (SELECT COUNT(*) FROM module m   WHERE m.course_id = c.course_id) AS modules,
               (SELECT COUNT(*) FROM resource r WHERE r.course_id = c.course_id) AS resources
          FROM enrollment e
          JOIN course c          ON c.course_id = e.course_id
          JOIN course_catalog cc ON cc.code = c.code
          JOIN person p          ON p.per_id = c.teacher_id
         WHERE e.student_id = %s
         ORDER BY (e.status = 'Enrolled') DESC, c.year DESC, c.code
    """, (me,))
    assistant_roles = query("""
        SELECT c.course_id, c.code, cc.title, ca.job_type, ca.start_date, ca.end_date
          FROM course_assistant ca
          JOIN course c          ON c.course_id = ca.course_id
          JOIN course_catalog cc ON cc.code = c.code
         WHERE ca.student_id = %s
         ORDER BY ca.start_date DESC
    """, (me,))
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")   # due_at is stored as text
    upcoming = query("""
        SELECT a.assign_id, a.title, a.type, a.due_at, a.maximum_score,
               c.course_id, c.code
          FROM enrollment e
          JOIN course c     ON c.course_id = e.course_id
          JOIN assignment a ON a.course_id = c.course_id
         WHERE e.student_id = %s AND e.status = 'Enrolled'
           AND a.status = 'Published' AND a.due_at >= %s
           AND NOT EXISTS (SELECT 1 FROM submission s
                            WHERE s.enrollment_id = e.enrollment_id
                              AND s.assign_id = a.assign_id)
         ORDER BY a.due_at
         LIMIT 6
    """, (me, now))
    return render_template("student/dashboard.html", enrolled=enrolled,
                           assistant_roles=assistant_roles, upcoming=upcoming,
                           active_count=sum(1 for c in enrolled if c["status"] == "Enrolled"))


@courses_bp.route("/student/courses")
@role_required("student")
def student_courses():
    q = (request.args.get("q") or "").strip()
    semester = request.args.get("semester", "")
    page = max(request.args.get("page", 1, type=int) or 1, 1)
    where, params = ["c.is_archived = 0"], [g.user["per_id"], g.user["per_id"]]
    if q:
        where.append("""(c.code ILIKE %s OR cc.title ILIKE %s
                         OR (p.per_fname || ' ' || p.per_lname) ILIKE %s)""")
        params += [f"%{q}%"] * 3
    if semester in SEMESTERS:
        where.append("c.semester = %s")
        params.append(semester)
    where_sql = " AND ".join(where)
    base = f"""
          FROM course c
          JOIN course_catalog cc ON cc.code = c.code
          JOIN person p          ON p.per_id = c.teacher_id
          LEFT JOIN enrollment e ON e.course_id = c.course_id AND e.student_id = %s
          LEFT JOIN course_assistant ca ON ca.course_id = c.course_id AND ca.student_id = %s
         WHERE {where_sql}"""
    total = query_one("SELECT COUNT(*) AS n" + base, params)["n"]
    rows = query(f"""
        SELECT c.course_id, c.code, cc.title, cc.description, cc.credits,
               c.semester, c.year, c.section, c.capacity,
               p.per_fname || ' ' || p.per_lname AS teacher_name,
               (SELECT COUNT(*) FROM enrollment x WHERE x.course_id = c.course_id) AS taken,
               e.enrollment_id IS NOT NULL AS is_enrolled,
               ca.assistant_id IS NOT NULL AS is_assistant
        {base}
         ORDER BY c.year DESC, c.semester, c.code, c.section
         LIMIT %s OFFSET %s""", params + [PAGE_SIZE, (page - 1) * PAGE_SIZE])
    pages = max((total + PAGE_SIZE - 1) // PAGE_SIZE, 1)
    return render_template("student/courses.html", courses=rows, q=q, semester=semester,
                           page=page, pages=pages, total=total)


@courses_bp.route("/student/courses/<int:course_id>/enroll", methods=["POST"])
@role_required("student")
def enroll(course_id):
    me = g.user["per_id"]
    db = get_db()
    with db.cursor() as cur:
        # Locking the course row makes seat checks + assignment one-at-a-time,
        # so the last seat can never be given to two students.
        cur.execute("""SELECT c.course_id, c.capacity, c.is_archived, c.code,
                              c.semester, c.year
                         FROM course c WHERE c.course_id = %s FOR UPDATE""", (course_id,))
        course = cur.fetchone()
        if course is None:
            abort(404)
        if course["is_archived"]:
            raise FormError("This course is archived and is no longer open for enrollment.")
        cur.execute("SELECT 1 FROM enrollment WHERE student_id=%s AND course_id=%s", (me, course_id))
        if cur.fetchone():
            raise FormError("You are already enrolled in this course.")
        cur.execute("SELECT 1 FROM course_assistant WHERE student_id=%s AND course_id=%s", (me, course_id))
        if cur.fetchone():
            raise FormError("You are an assistant for this course, so you can't enroll in it as a student.")
        cur.execute("SELECT seat_number FROM enrollment WHERE course_id=%s", (course_id,))
        used = {r["seat_number"] for r in cur.fetchall()}
        free = [s for s in range(1, course["capacity"] + 1) if s not in used]
        if not free:
            raise FormError(f'Sorry, {course["code"]} is full - all {course["capacity"]} seats are taken.')
        seat = free[0]
        new_id = next_id(cur, "enrollment", "enrollment_id")
        cur.execute("""INSERT INTO enrollment
                         (enrollment_id, student_id, course_id, enrollment_date,
                          seat_number, status, final_grade)
                       VALUES (%s, %s, %s, %s, %s, 'Enrolled', NULL)""",
                    (new_id, me, course_id, dt.date.today(), seat))
    db.commit()
    flash(f'You\'re in! You are enrolled in {course["code"]} (seat {seat}).', "success")
    return redirect(url_for("courses.course_page", course_id=course_id))


# ==========================================================================
# SHARED COURSE PAGE  (students, assistants, owning teacher)
# ==========================================================================
@courses_bp.route("/courses/<int:course_id>")
def course_page(course_id):
    if g.user is None:
        abort(401)
    course = fetch_course(course_id)
    if course is None:
        abort(404)
    me = g.user["per_id"]
    if g.user["role"] == "teacher":
        if course["teacher_id"] != me:
            abort(403)
        viewer = "teacher"
    else:
        if query_one("SELECT 1 AS x FROM enrollment WHERE student_id=%s AND course_id=%s", (me, course_id)):
            viewer = "student"
        elif query_one("SELECT 1 AS x FROM course_assistant WHERE student_id=%s AND course_id=%s", (me, course_id)):
            viewer = "assistant"
        else:
            abort(403)

    modules = query("SELECT module_id, title FROM module WHERE course_id=%s ORDER BY module_id", (course_id,))
    resources = query("""
        SELECT r.resource_id, r.title, r.description, r.type, r.content, r.upload_date,
               mr.module_id
          FROM resource r LEFT JOIN module_resource mr ON mr.resource_id = r.resource_id
         WHERE r.course_id = %s ORDER BY r.upload_date DESC, r.resource_id""", (course_id,))
    hide_drafts = "" if viewer == "teacher" else "AND a.status <> 'Draft'"
    assignments = query(f"""
        SELECT a.assign_id, a.title, a.type, a.status, a.due_at, a.maximum_score,
               ma.module_id
          FROM assignment a LEFT JOIN module_assignment ma ON ma.assign_id = a.assign_id
         WHERE a.course_id = %s {hide_drafts} ORDER BY a.due_at""", (course_id,))
    assistants = query("""
        SELECT p.per_fname || ' ' || p.per_lname AS name, ca.job_type
          FROM course_assistant ca JOIN person p ON p.per_id = ca.student_id
         WHERE ca.course_id = %s
           AND ca.start_date <= CURRENT_DATE
           AND (ca.end_date IS NULL OR ca.end_date >= CURRENT_DATE)
         ORDER BY p.per_lname""", (course_id,))

    sections = []
    for m in modules:
        sections.append({"module": m,
                         "resources": [r for r in resources if r["module_id"] == m["module_id"]],
                         "assignments": [a for a in assignments if a["module_id"] == m["module_id"]]})
    module_ids = {m["module_id"] for m in modules}
    general = {"resources": [r for r in resources if r["module_id"] not in module_ids],
               "assignments": [a for a in assignments if a["module_id"] not in module_ids]}
    return render_template("course.html", course=course, viewer=viewer, sections=sections,
                           general=general, assistants=assistants, seats=seats_info(course))


# ==========================================================================
# TEACHER: dashboard + offerings
# ==========================================================================
@courses_bp.route("/teacher/dashboard")
@role_required("teacher")
def teacher_dashboard():
    me = g.user["per_id"]
    courses = query("""
        SELECT c.course_id, c.code, cc.title, c.semester, c.year, c.section,
               c.capacity, c.is_archived,
               (SELECT COUNT(*) FROM enrollment e WHERE e.course_id = c.course_id) AS taken,
               (SELECT COUNT(*) FROM course_assistant a WHERE a.course_id = c.course_id) AS assistants,
               (SELECT COUNT(*) FROM module m WHERE m.course_id = c.course_id) AS modules,
               (SELECT COUNT(*) FROM resource r WHERE r.course_id = c.course_id) AS resources
          FROM course c JOIN course_catalog cc ON cc.code = c.code
         WHERE c.teacher_id = %s
         ORDER BY c.is_archived, c.year DESC, c.code, c.section""", (me,))
    recent = query("""
        SELECT p.per_fname || ' ' || p.per_lname AS student_name, c.code,
               c.course_id, e.enrollment_date
          FROM enrollment e
          JOIN course c ON c.course_id = e.course_id
          JOIN person p ON p.per_id = e.student_id
         WHERE c.teacher_id = %s
         ORDER BY e.enrollment_date DESC, e.enrollment_id DESC LIMIT 6""", (me,))
    active = [c for c in courses if not c["is_archived"]]
    stats = {"active": len(active), "archived": len(courses) - len(active),
             "students": sum(c["taken"] for c in active),
             "seats": sum(c["capacity"] for c in active)}
    return render_template("teacher/dashboard.html", courses=courses, recent=recent, stats=stats)


@courses_bp.route("/teacher/courses")
@role_required("teacher")
def teacher_courses():
    me = g.user["per_id"]
    show = request.args.get("show", "active")
    flt = {"active": "AND c.is_archived = 0", "archived": "AND c.is_archived = 1"}.get(show, "")
    courses = query(f"""
        SELECT c.course_id, c.code, cc.title, cc.credits, c.semester, c.year, c.section,
               c.capacity, c.is_archived,
               (SELECT COUNT(*) FROM enrollment e WHERE e.course_id = c.course_id) AS taken,
               (SELECT COALESCE(MAX(seat_number), 0) FROM enrollment e
                 WHERE e.course_id = c.course_id) AS top_seat
          FROM course c JOIN course_catalog cc ON cc.code = c.code
         WHERE c.teacher_id = %s {flt}
         ORDER BY c.is_archived, c.year DESC, c.code, c.section""", (me,))
    catalog = query("SELECT code, title, credits FROM course_catalog ORDER BY code")
    editing = request.args.get("edit", type=int)
    return render_template("teacher/courses.html", courses=courses, catalog=catalog,
                           show=show, editing=editing, this_year=dt.date.today().year)


def _offering_fields():
    return {"semester": clean_choice("semester", "semester", SEMESTERS),
            "year": clean_int("year", "The year", 2000, 2100),
            "section": _clean_section(),
            "capacity": clean_int("capacity", "Capacity", CAPACITY_MIN, CAPACITY_MAX)}


def _clean_section():
    value = (request.form.get("section") or "01").strip()
    if not re.fullmatch(r"[A-Za-z0-9]{1,10}", value):
        raise FormError("The section must be 1-10 letters or digits (for example 01 or A).")
    return value


def _ensure_offering_is_unique(cur, code, f, ignore_id=None):
    cur.execute("""SELECT course_id FROM course
                    WHERE code=%s AND semester=%s AND year=%s AND section=%s
                      AND course_id <> COALESCE(%s, -1)""",
                (code, f["semester"], f["year"], f["section"], ignore_id))
    if cur.fetchone():
        raise FormError(f'{code} already has a section "{f["section"]}" in '
                        f'{f["semester"]} {f["year"]}. Choose another section.')


@courses_bp.route("/teacher/courses/create", methods=["POST"])
@role_required("teacher")
def create_course():
    code = (request.form.get("code") or "").strip()
    if not query_one("SELECT 1 AS x FROM course_catalog WHERE code=%s", (code,)):
        raise FormError("Please choose a course from the catalog.")
    f = _offering_fields()
    db = get_db()
    with db.cursor() as cur:
        _ensure_offering_is_unique(cur, code, f)
        cid = next_id(cur, "course", "course_id")
        cur.execute("""INSERT INTO course (course_id, code, teacher_id, semester, year,
                                           section, capacity, is_archived)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,0)""",
                    (cid, code, g.user["per_id"], f["semester"], f["year"], f["section"], f["capacity"]))
    db.commit()
    flash(f"{code} ({f['semester']} {f['year']}, section {f['section']}) is now open for students.", "success")
    return redirect(url_for("courses.teacher_courses"))


@courses_bp.route("/teacher/courses/<int:course_id>/edit", methods=["POST"])
@teacher_course
def edit_course(course):
    f = _offering_fields()
    db = get_db()
    with db.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n, COALESCE(MAX(seat_number),0) AS top "
                    "FROM enrollment WHERE course_id=%s", (course["course_id"],))
        used = cur.fetchone()
        if f["capacity"] < used["n"] or f["capacity"] < used["top"]:
            floor = max(used["n"], used["top"])
            raise FormError(f"Capacity can't go below {floor}: {used['n']} students are enrolled "
                            f"and the highest seat in use is {used['top']}.")
        _ensure_offering_is_unique(cur, course["code"], f, ignore_id=course["course_id"])
        cur.execute("""UPDATE course SET semester=%s, year=%s, section=%s, capacity=%s
                        WHERE course_id=%s""",
                    (f["semester"], f["year"], f["section"], f["capacity"], course["course_id"]))
    db.commit()
    flash("Course details saved.", "success")
    return redirect(url_for("courses.teacher_courses"))


@courses_bp.route("/teacher/courses/<int:course_id>/archive", methods=["POST"])
@teacher_course
def archive_course(course):
    restore = request.form.get("action") == "restore"
    db = get_db()
    with db.cursor() as cur:
        cur.execute("UPDATE course SET is_archived=%s WHERE course_id=%s",
                    (0 if restore else 1, course["course_id"]))
    db.commit()
    flash(f'{course["code"]} has been restored and is open for enrollment again.' if restore else
          f'{course["code"]} is archived. Enrolled students keep their access; no one new can join.',
          "success")
    return redirect(url_for("courses.teacher_courses", show="all"))


# ==========================================================================
# TEACHER: student roster
# ==========================================================================
@courses_bp.route("/teacher/courses/<int:course_id>/students")
@teacher_course
def teacher_students(course):
    q = (request.args.get("q") or "").strip()
    params, extra = [course["course_id"]], ""
    if q:
        extra = """AND (p.per_fname ILIKE %s OR p.per_lname ILIKE %s
                    OR (p.per_fname || ' ' || p.per_lname) ILIKE %s
                    OR s.student_number ILIKE %s OR l.email ILIKE %s)"""
        params += [f"%{q}%"] * 5
    roster = query(f"""
        SELECT e.enrollment_id, e.seat_number, e.enrollment_date, e.status, e.final_grade,
               p.per_fname, p.per_lname, s.student_number, s.std_major, l.email,
               (SELECT COUNT(*) FROM submission sb WHERE sb.enrollment_id = e.enrollment_id) AS submissions
          FROM enrollment e
          JOIN student s ON s.per_id = e.student_id
          JOIN person p  ON p.per_id = s.per_id
          JOIN login l   ON l.login_id = p.login_id
         WHERE e.course_id = %s {extra}
         ORDER BY e.seat_number""", params)
    return render_template("teacher/students.html", course=course, roster=roster, q=q,
                           seats=seats_info(course))


@courses_bp.route("/teacher/courses/<int:course_id>/students/<int:enrollment_id>/update", methods=["POST"])
@teacher_course
def update_enrollment(course, enrollment_id):
    status = clean_choice("status", "status", ENROLLMENT_STATUSES)
    raw = (request.form.get("final_grade") or "").strip()
    grade = None
    if raw:
        try:
            grade = Decimal(raw)
        except InvalidOperation:
            raise FormError("The final grade must be a number.") from None
        if not (Decimal(0) <= grade <= Decimal(100)) or grade != grade.quantize(Decimal("0.01")):
            raise FormError("The final grade must be between 0 and 100, with at most two decimals.")
    db = get_db()
    with db.cursor() as cur:
        cur.execute("""UPDATE enrollment SET status=%s, final_grade=%s
                        WHERE enrollment_id=%s AND course_id=%s""",
                    (status, grade, enrollment_id, course["course_id"]))
        if cur.rowcount == 0:
            abort(404)
    db.commit()
    flash("Student record updated.", "success")
    return redirect(_back(url_for("courses.teacher_students", course_id=course["course_id"])))


@courses_bp.route("/teacher/courses/<int:course_id>/students/<int:enrollment_id>/remove", methods=["POST"])
@teacher_course
def remove_enrollment(course, enrollment_id):
    db = get_db()
    with db.cursor() as cur:
        cur.execute("""SELECT e.enrollment_id, p.per_fname,
                              (SELECT COUNT(*) FROM submission sb
                                WHERE sb.enrollment_id = e.enrollment_id) AS submissions
                         FROM enrollment e JOIN person p ON p.per_id = e.student_id
                        WHERE e.enrollment_id=%s AND e.course_id=%s FOR UPDATE OF e""",
                    (enrollment_id, course["course_id"]))
        row = cur.fetchone()
        if row is None:
            abort(404)
        if row["submissions"]:
            raise FormError(f'{row["per_fname"]} has {row["submissions"]} submission(s) in this course, '
                            "so the enrollment can't be removed without erasing their work.")
        cur.execute("DELETE FROM enrollment WHERE enrollment_id=%s", (enrollment_id,))
    db.commit()
    flash(f'{row["per_fname"]} was removed from the course and their seat is free again.', "success")
    return redirect(url_for("courses.teacher_students", course_id=course["course_id"]))


# ==========================================================================
# TEACHER: course assistants
# ==========================================================================
def _assistant_status(a, today):
    if a["start_date"] > today:
        return "Scheduled"
    if a["end_date"] is not None and a["end_date"] < today:
        return "Ended"
    return "Active"


@courses_bp.route("/teacher/courses/<int:course_id>/assistants")
@teacher_course
def teacher_assistants(course):
    today = dt.date.today()
    assistants = query("""
        SELECT ca.assistant_id, ca.job_type, ca.start_date, ca.end_date,
               p.per_fname, p.per_lname, s.student_number, l.email
          FROM course_assistant ca
          JOIN student s ON s.per_id = ca.student_id
          JOIN person p  ON p.per_id = s.per_id
          JOIN login l   ON l.login_id = p.login_id
         WHERE ca.course_id = %s ORDER BY ca.start_date, p.per_lname""", (course["course_id"],))
    for a in assistants:
        a["status"] = _assistant_status(a, today)
    q = (request.args.get("q") or "").strip()
    candidates = []
    if len(q) >= 2:
        candidates = query("""
            SELECT s.per_id, p.per_fname, p.per_lname, s.student_number, s.std_major, l.email
              FROM student s
              JOIN person p ON p.per_id = s.per_id
              JOIN login l  ON l.login_id = p.login_id
             WHERE l.is_active = 1
               AND NOT EXISTS (SELECT 1 FROM enrollment e
                                WHERE e.student_id = s.per_id AND e.course_id = %s)
               AND NOT EXISTS (SELECT 1 FROM course_assistant a
                                WHERE a.student_id = s.per_id AND a.course_id = %s)
               AND (p.per_fname ILIKE %s OR p.per_lname ILIKE %s
                    OR (p.per_fname || ' ' || p.per_lname) ILIKE %s
                    OR s.student_number ILIKE %s OR l.email ILIKE %s)
             ORDER BY p.per_lname, p.per_fname LIMIT 10""",
            [course["course_id"]] * 2 + [f"%{q}%"] * 5)
    return render_template("teacher/assistants.html", course=course, assistants=assistants,
                           q=q, candidates=candidates, today=today)


def _assistant_fields():
    job = clean_choice("job_type", "role", JOB_TYPES)
    start = clean_date("start_date", "start date")
    end = clean_date("end_date", "end date", required=False)
    if end is not None and end < start:
        raise FormError("The end date can't be before the start date.")
    return job, start, end


@courses_bp.route("/teacher/courses/<int:course_id>/assistants/appoint", methods=["POST"])
@teacher_course
def appoint_assistant(course):
    student_id = request.form.get("student_id", type=int)
    job, start, end = _assistant_fields()
    db = get_db()
    with db.cursor() as cur:
        cur.execute("""SELECT p.per_fname FROM student s JOIN person p ON p.per_id = s.per_id
                        WHERE s.per_id = %s""", (student_id,))
        student = cur.fetchone()
        if student is None:
            raise FormError("That student could not be found.")
        cur.execute("SELECT 1 FROM enrollment WHERE student_id=%s AND course_id=%s",
                    (student_id, course["course_id"]))
        if cur.fetchone():
            raise FormError(f'{student["per_fname"]} is enrolled in this course as a student, '
                            "so they can't also be its assistant.")
        cur.execute("SELECT 1 FROM course_assistant WHERE student_id=%s AND course_id=%s",
                    (student_id, course["course_id"]))
        if cur.fetchone():
            raise FormError(f'{student["per_fname"]} is already an assistant for this course.')
        aid = next_id(cur, "course_assistant", "assistant_id")
        cur.execute("""INSERT INTO course_assistant
                         (assistant_id, student_id, course_id, job_type, start_date, end_date)
                       VALUES (%s,%s,%s,%s,%s,%s)""",
                    (aid, student_id, course["course_id"], job, start, end))
    db.commit()
    flash(f'{student["per_fname"]} is now a {job} for {course["code"]}.', "success")
    return redirect(url_for("courses.teacher_assistants", course_id=course["course_id"]))


@courses_bp.route("/teacher/courses/<int:course_id>/assistants/<int:assistant_id>/update", methods=["POST"])
@teacher_course
def update_assistant(course, assistant_id):
    job, start, end = _assistant_fields()
    db = get_db()
    with db.cursor() as cur:
        cur.execute("""UPDATE course_assistant SET job_type=%s, start_date=%s, end_date=%s
                        WHERE assistant_id=%s AND course_id=%s""",
                    (job, start, end, assistant_id, course["course_id"]))
        if cur.rowcount == 0:
            abort(404)
    db.commit()
    flash("Assistant appointment updated.", "success")
    return redirect(url_for("courses.teacher_assistants", course_id=course["course_id"]))


@courses_bp.route("/teacher/courses/<int:course_id>/assistants/<int:assistant_id>/remove", methods=["POST"])
@teacher_course
def remove_assistant(course, assistant_id):
    db = get_db()
    with db.cursor() as cur:
        cur.execute("DELETE FROM course_assistant WHERE assistant_id=%s AND course_id=%s",
                    (assistant_id, course["course_id"]))
        if cur.rowcount == 0:
            abort(404)
    db.commit()
    flash("Assistant appointment ended and removed.", "success")
    return redirect(url_for("courses.teacher_assistants", course_id=course["course_id"]))


# ==========================================================================
# TEACHER: modules
# ==========================================================================
@courses_bp.route("/teacher/courses/<int:course_id>/modules")
@teacher_course
def teacher_modules(course):
    modules = query("""
        SELECT m.module_id, m.title,
               (SELECT COUNT(*) FROM module_resource mr WHERE mr.module_id = m.module_id) AS resources,
               (SELECT COUNT(*) FROM module_assignment ma WHERE ma.module_id = m.module_id) AS assignments
          FROM module m WHERE m.course_id = %s ORDER BY m.module_id""", (course["course_id"],))
    return render_template("teacher/modules.html", course=course, modules=modules)


@courses_bp.route("/teacher/courses/<int:course_id>/modules/create", methods=["POST"])
@teacher_course
def create_module(course):
    title = clean_text("title", "module title", 100)
    db = get_db()
    with db.cursor() as cur:
        mid = next_id(cur, "module", "module_id")
        cur.execute("INSERT INTO module (module_id, course_id, title) VALUES (%s,%s,%s)",
                    (mid, course["course_id"], title))
    db.commit()
    flash(f'Module "{title}" added.', "success")
    return redirect(url_for("courses.teacher_modules", course_id=course["course_id"]))


@courses_bp.route("/teacher/courses/<int:course_id>/modules/<int:module_id>/update", methods=["POST"])
@teacher_course
def update_module(course, module_id):
    title = clean_text("title", "module title", 100)
    db = get_db()
    with db.cursor() as cur:
        cur.execute("UPDATE module SET title=%s WHERE module_id=%s AND course_id=%s",
                    (title, module_id, course["course_id"]))
        if cur.rowcount == 0:
            abort(404)
    db.commit()
    flash("Module renamed.", "success")
    return redirect(url_for("courses.teacher_modules", course_id=course["course_id"]))


@courses_bp.route("/teacher/courses/<int:course_id>/modules/<int:module_id>/delete", methods=["POST"])
@teacher_course
def delete_module(course, module_id):
    db = get_db()
    with db.cursor() as cur:
        # Resources and assignments are NOT deleted - they simply move back to
        # "General materials" (only their link to the module is removed).
        cur.execute("DELETE FROM module WHERE module_id=%s AND course_id=%s",
                    (module_id, course["course_id"]))
        if cur.rowcount == 0:
            abort(404)
    db.commit()
    flash("Module deleted. Its resources and assignments were kept as general course materials.", "success")
    return redirect(url_for("courses.teacher_modules", course_id=course["course_id"]))


# ==========================================================================
# TEACHER: resources
# ==========================================================================
def _module_belongs_to_course(cur, module_id, course_id):
    cur.execute("SELECT 1 FROM module WHERE module_id=%s AND course_id=%s", (module_id, course_id))
    return cur.fetchone() is not None


def _resource_fields():
    return {"title": clean_text("title", "title", 100),
            "description": clean_text("description", "description", 500, required=False),
            "type": clean_choice("type", "resource type", RESOURCE_TYPES),
            "content": clean_url("content", "link"),
            "module_id": request.form.get("module_id", type=int)}


def _place_resource(cur, resource_id, module_id, course_id):
    """module_resource.resource_id is its primary key: a resource sits in at
    most one module.  No module = delete the placement row."""
    if module_id is None:
        cur.execute("DELETE FROM module_resource WHERE resource_id=%s", (resource_id,))
        return
    if not _module_belongs_to_course(cur, module_id, course_id):
        raise FormError("That module doesn't belong to this course.")
    cur.execute("""INSERT INTO module_resource (resource_id, module_id) VALUES (%s,%s)
                   ON CONFLICT (resource_id) DO UPDATE SET module_id = EXCLUDED.module_id""",
                (resource_id, module_id))


@courses_bp.route("/teacher/courses/<int:course_id>/resources")
@teacher_course
def teacher_resources(course):
    flt = request.args.get("module", "")
    where, params = "", [course["course_id"]]
    if flt == "none":
        where = "AND mr.module_id IS NULL"
    elif flt.isdigit():
        where, params = "AND mr.module_id = %s", params + [int(flt)]
    resources = query(f"""
        SELECT r.resource_id, r.title, r.description, r.type, r.content, r.upload_date,
               mr.module_id, m.title AS module_title
          FROM resource r
          LEFT JOIN module_resource mr ON mr.resource_id = r.resource_id
          LEFT JOIN module m           ON m.module_id = mr.module_id
         WHERE r.course_id = %s {where}
         ORDER BY r.upload_date DESC, r.resource_id DESC""", params)
    modules = query("SELECT module_id, title FROM module WHERE course_id=%s ORDER BY module_id",
                    (course["course_id"],))
    return render_template("teacher/resources.html", course=course, resources=resources,
                           modules=modules, flt=flt)


@courses_bp.route("/teacher/courses/<int:course_id>/resources/create", methods=["POST"])
@teacher_course
def create_resource(course):
    f = _resource_fields()
    db = get_db()
    with db.cursor() as cur:
        rid = next_id(cur, "resource", "resource_id")
        cur.execute("""INSERT INTO resource (resource_id, course_id, title, description,
                                             type, content, upload_date)
                       VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                    (rid, course["course_id"], f["title"], f["description"], f["type"],
                     f["content"], dt.date.today()))
        _place_resource(cur, rid, f["module_id"], course["course_id"])
    db.commit()
    flash(f'"{f["title"]}" was added to the course.', "success")
    return redirect(url_for("courses.teacher_resources", course_id=course["course_id"]))


@courses_bp.route("/teacher/courses/<int:course_id>/resources/<int:resource_id>/update", methods=["POST"])
@teacher_course
def update_resource(course, resource_id):
    f = _resource_fields()
    db = get_db()
    with db.cursor() as cur:
        cur.execute("""UPDATE resource SET title=%s, description=%s, type=%s, content=%s
                        WHERE resource_id=%s AND course_id=%s""",
                    (f["title"], f["description"], f["type"], f["content"],
                     resource_id, course["course_id"]))
        if cur.rowcount == 0:
            abort(404)
        _place_resource(cur, resource_id, f["module_id"], course["course_id"])
    db.commit()
    flash("Resource updated.", "success")
    return redirect(url_for("courses.teacher_resources", course_id=course["course_id"]))


@courses_bp.route("/teacher/courses/<int:course_id>/resources/<int:resource_id>/delete", methods=["POST"])
@teacher_course
def delete_resource(course, resource_id):
    db = get_db()
    with db.cursor() as cur:
        cur.execute("DELETE FROM resource WHERE resource_id=%s AND course_id=%s",
                    (resource_id, course["course_id"]))
        if cur.rowcount == 0:
            abort(404)
    db.commit()
    flash("Resource deleted.", "success")
    return redirect(url_for("courses.teacher_resources", course_id=course["course_id"]))
