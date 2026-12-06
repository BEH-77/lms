"""Schola grading and analytics module (Yassine's contribution).

Uses the existing 34-table PostgreSQL schema without schema changes.
Register with: app.register_blueprint(analytics_bp)

Integration contract:
- db.connect_db() returns a Psycopg 3 connection.
- Default session keys: per_id and role (role = "teacher" or "student").
- Alternatively configure SCHOLA_USER_RESOLVER as a callable returning
  {"per_id": int, "role": "teacher"|"student"}.
- Optional SCHOLA_AI_GRADE callable:
  (question_text, answer_text, rubric, max_points) -> numeric score.
  It only creates a suggestion; a teacher must set the final score.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from functools import wraps
from secrets import token_urlsafe
from hmac import compare_digest

from flask import (
    Blueprint, current_app, flash, redirect, render_template, request,
    session, url_for
)
from psycopg.rows import dict_row

analytics_bp = Blueprint("analytics", __name__)


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _connect():
    factory = current_app.config.get("SCHOLA_DB_CONNECT")
    if factory:
        return factory()
    # Matches the project's documented shared database helper.
    from db import connect_db
    return connect_db()


def _user():
    resolver = current_app.config.get("SCHOLA_USER_RESOLVER")
    if resolver:
        result = resolver()
        if not result:
            return None
        return {
            "per_id": result.get("per_id"),
            "role": str(result.get("role", "")).lower()
        }
    per_id = session.get("per_id", session.get("user_id"))
    role = str(session.get("role", "")).lower()
    if per_id is None or role not in ("teacher", "student"):
        return None
    try:
        per_id = int(per_id)
    except (TypeError, ValueError):
        return None
    return {"per_id": per_id, "role": role}


def _role_required(role):
    def decorator(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            user = _user()
            if not user:
                flash("Please sign in to continue.", "warning")
                return redirect(url_for("auth.login"))
            if user["role"] != role:
                flash("You are not authorized to access that page.", "danger")
                return redirect(url_for("auth.login"))
            return fn(*args, **kwargs)
        return wrapped
    return decorator


def _csrf_token():
    if "_analytics_csrf" not in session:
        session["_analytics_csrf"] = token_urlsafe(32)
    return session["_analytics_csrf"]


def _check_csrf():
    expected = session.get("_analytics_csrf", "")
    supplied = request.form.get("csrf_token", "")
    if not expected or not supplied or not compare_digest(expected, supplied):
        flash("Your form expired. Please try again.", "danger")
        return False
    return True


@analytics_bp.context_processor
def inject_analytics_csrf():
    return {"analytics_csrf_token": _csrf_token}


def _db():
    return _connect()


def _teacher_owns_submission(cur, teacher_id, submission_id):
    cur.execute(
        """
        SELECT s.submission_id, s.enrollment_id, s.assign_id, s.status,
               s.ai_score, s.final_score, a.title AS assignment_title,
               a.maximum_score, a.course_id, c.code, cc.title AS course_title,
               e.student_id, p.per_fname, p.per_lname
        FROM submission s
        JOIN assignment a ON a.assign_id = s.assign_id
        JOIN course c ON c.course_id = a.course_id
        JOIN course_catalog cc ON cc.code = c.code
        JOIN enrollment e ON e.enrollment_id = s.enrollment_id
        JOIN person p ON p.per_id = e.student_id
        WHERE s.submission_id = %s AND c.teacher_id = %s
        """,
        (submission_id, teacher_id)
    )
    return cur.fetchone()


def _recalculate_submission(cur, submission_id):
    """Finalize only when every assigned question has a scored latest attempt."""
    cur.execute(
        """
        WITH latest AS (
            SELECT DISTINCT ON (at.question_id)
                   at.question_id, at.final_score
            FROM attempt at
            WHERE at.submission_id = %s
            ORDER BY at.question_id, at.attempt_number DESC,
                     at.attempted_at DESC, at.attempt_id DESC
        ),
        totals AS (
            SELECT COUNT(aq.question_id) AS required_count,
                   COUNT(l.question_id) FILTER
                       (WHERE l.final_score IS NOT NULL) AS scored_count,
                   COALESCE(SUM(l.final_score), 0) AS total_score
            FROM submission s
            JOIN assignment_question aq ON aq.assign_id = s.assign_id
            LEFT JOIN latest l ON l.question_id = aq.question_id
            WHERE s.submission_id = %s
        )
        UPDATE submission s
        SET final_score = CASE
                WHEN t.required_count > 0
                 AND t.required_count = t.scored_count
                THEN t.total_score ELSE NULL END,
            status = CASE
                WHEN t.required_count > 0
                 AND t.required_count = t.scored_count
                THEN 'Graded' ELSE 'Submitted' END
        FROM totals t
        WHERE s.submission_id = %s
        RETURNING s.status, s.final_score
        """,
        (submission_id, submission_id, submission_id)
    )
    return cur.fetchone()


def _valid_score(raw, maximum):
    try:
        score = Decimal(str(raw))
        maximum = Decimal(str(maximum))
    except (InvalidOperation, TypeError, ValueError):
        return None
    if not score.is_finite() or score < 0 or score > maximum:
        return None
    return score.quantize(Decimal("0.01"))


def _teacher_course(cur, teacher_id, course_id):
    cur.execute(
        """
        SELECT c.course_id, c.code, c.semester, c.year, c.section,
               cc.title AS course_title
        FROM course c
        JOIN course_catalog cc ON cc.code = c.code
        WHERE c.course_id = %s AND c.teacher_id = %s
        """,
        (course_id, teacher_id)
    )
    return cur.fetchone()


# ---------------------------------------------------------------------------
# Teacher grading dashboard and submission review
# ---------------------------------------------------------------------------

@analytics_bp.get("/teacher/grading")
@_role_required("teacher")
def teacher_grading():
    user = _user()
    conn = _db()
    try:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT s.submission_id, s.status, s.submitted_at,
                       s.ai_score, s.final_score, a.assign_id, a.title,
                       a.maximum_score, c.course_id, cc.title AS course_title,
                       e.student_id, p.per_fname, p.per_lname,
                       COUNT(DISTINCT at.attempt_id) AS attempt_count
                FROM submission s
                JOIN assignment a ON a.assign_id = s.assign_id
                JOIN course c ON c.course_id = a.course_id
                JOIN course_catalog cc ON cc.code = c.code
                JOIN enrollment e ON e.enrollment_id = s.enrollment_id
                JOIN person p ON p.per_id = e.student_id
                LEFT JOIN attempt at ON at.submission_id = s.submission_id
                WHERE c.teacher_id = %s
                GROUP BY s.submission_id, a.assign_id, a.title,
                         a.maximum_score, c.course_id, cc.title,
                         e.student_id, p.per_fname, p.per_lname
                ORDER BY s.submitted_at DESC NULLS LAST, s.submission_id DESC
                """,
                (user["per_id"],)
            )
            submissions = cur.fetchall()
        return render_template("teacher/grading.html", submissions=submissions)
    finally:
        conn.close()


@analytics_bp.get("/teacher/grading/<int:submission_id>")
@_role_required("teacher")
def review_submission(submission_id):
    user = _user()
    conn = _db()
    try:
        with conn.cursor(row_factory=dict_row) as cur:
            submission = _teacher_owns_submission(cur, user["per_id"], submission_id)
            if not submission:
                flash("Submission not found or not assigned to your course.", "danger")
                return redirect(url_for("analytics.teacher_grading"))

            cur.execute(
                """
                SELECT at.attempt_id, at.question_id, at.attempt_number,
                       at.answer_text, at.is_correct, at.ai_score,
                       at.final_score, at.time_spent, at.attempted_at,
                       q.question_text, q.points, q.grading_rubric,
                       CASE
                         WHEN mq.question_id IS NOT NULL THEN 'MCQ'
                         WHEN sa.question_id IS NOT NULL THEN 'Short answer'
                         WHEN eq.question_id IS NOT NULL THEN 'Essay'
                         ELSE 'Unknown'
                       END AS question_type
                FROM attempt at
                JOIN question q ON q.question_id = at.question_id
                LEFT JOIN mcq_question mq ON mq.question_id = q.question_id
                LEFT JOIN short_answer_question sa ON sa.question_id = q.question_id
                LEFT JOIN essay_question eq ON eq.question_id = q.question_id
                WHERE at.submission_id = %s
                ORDER BY at.question_id, at.attempt_number DESC
                """,
                (submission_id,)
            )
            attempts = cur.fetchall()

            cur.execute(
                """
                SELECT at.attempt_id, at.question_id, at.attempt_number,
                       STRING_AGG(qo.option_label || '. ' || qo.option_text,
                                  ', ' ORDER BY qo.option_label) AS selected_options
                FROM attempt at
                LEFT JOIN attempt_selected_option aso ON aso.attempt_id = at.attempt_id
                LEFT JOIN question_option qo ON qo.option_id = aso.option_id
                WHERE at.submission_id = %s
                GROUP BY at.attempt_id, at.question_id, at.attempt_number
                """,
                (submission_id,)
            )
            selections = {
                row["attempt_id"]: row["selected_options"] for row in cur.fetchall()
            }

        return render_template(
            "teacher/grading.html",
            submission=submission,
            attempts=attempts,
            selections=selections,
            detail=True
        )
    finally:
        conn.close()


@analytics_bp.post("/teacher/grading/attempt/<int:attempt_id>")
@_role_required("teacher")
def save_attempt_grade(attempt_id):
    if not _check_csrf():
        return redirect(request.referrer or url_for("analytics.teacher_grading"))
    user = _user()
    conn = _db()
    try:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT at.submission_id, q.points, s.assign_id
                FROM attempt at
                JOIN question q ON q.question_id = at.question_id
                JOIN submission s ON s.submission_id = at.submission_id
                JOIN assignment a ON a.assign_id = s.assign_id
                JOIN course c ON c.course_id = a.course_id
                WHERE at.attempt_id = %s AND c.teacher_id = %s
                """,
                (attempt_id, user["per_id"])
            )
            row = cur.fetchone()
            if not row:
                flash("Attempt not found or not authorized.", "danger")
                return redirect(url_for("analytics.teacher_grading"))

            score = _valid_score(request.form.get("final_score"), row["points"])
            if score is None:
                flash(f"Enter a score between 0 and {row['points']}.", "danger")
                return redirect(url_for("analytics.review_submission",
                                        submission_id=row["submission_id"]))

            cur.execute(
                "UPDATE attempt SET final_score = %s WHERE attempt_id = %s",
                (score, attempt_id)
            )
            result = _recalculate_submission(cur, row["submission_id"])
        conn.commit()
        if result and result["status"] == "Graded":
            flash("Question grade saved. The assignment is now fully graded.", "success")
        else:
            flash("Question grade saved. Other questions still need grading.", "success")
        return redirect(url_for("analytics.review_submission",
                                submission_id=row["submission_id"]))
    except Exception:
        conn.rollback()
        current_app.logger.exception("Could not save attempt grade")
        flash("Could not save the grade. Please try again.", "danger")
        return redirect(url_for("analytics.teacher_grading"))
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Objective auto-grading (MCQ and exact accepted short answers)
# ---------------------------------------------------------------------------

@analytics_bp.post("/teacher/grading/auto-grade/<int:submission_id>")
@_role_required("teacher")
def auto_grade_objective(submission_id):
    if not _check_csrf():
        return redirect(request.referrer or url_for("analytics.teacher_grading"))
    user = _user()
    conn = _db()
    graded_count = 0
    try:
        with conn.cursor(row_factory=dict_row) as cur:
            submission = _teacher_owns_submission(cur, user["per_id"], submission_id)
            if not submission:
                flash("Submission not found or not authorized.", "danger")
                return redirect(url_for("analytics.teacher_grading"))

            cur.execute(
                """
                SELECT at.attempt_id, at.question_id, at.answer_text, q.points,
                       CASE
                         WHEN mq.question_id IS NOT NULL THEN 'MCQ'
                         WHEN sa.question_id IS NOT NULL THEN 'SHORT'
                         ELSE 'OTHER'
                       END AS qtype,
                       mq.allows_multiple_answers
                FROM attempt at
                JOIN question q ON q.question_id = at.question_id
                LEFT JOIN mcq_question mq ON mq.question_id = q.question_id
                LEFT JOIN short_answer_question sa ON sa.question_id = q.question_id
                WHERE at.submission_id = %s AND at.final_score IS NULL
                """,
                (submission_id,)
            )
            rows = cur.fetchall()

            for row in rows:
                correct = False
                if row["qtype"] == "MCQ":
                    cur.execute(
                        "SELECT option_id FROM question_option WHERE question_id = %s AND is_correct = 1",
                        (row["question_id"],)
                    )
                    correct_ids = {r["option_id"] for r in cur.fetchall()}
                    cur.execute(
                        "SELECT aso.option_id, qo.question_id FROM attempt_selected_option aso "
                        "JOIN question_option qo ON qo.option_id = aso.option_id "
                        "WHERE aso.attempt_id = %s",
                        (row["attempt_id"],)
                    )
                    selected_rows = cur.fetchall()
                    # Treat any cross-question option link as invalid rather than
                    # silently ignoring it (the schema documents this app rule).
                    selected_ids = {
                        r["option_id"] for r in selected_rows
                        if r["question_id"] == row["question_id"]
                    }
                    has_foreign_option = any(
                        r["question_id"] != row["question_id"] for r in selected_rows
                    )
                    if has_foreign_option:
                        selected_ids.add(-1)
                    correct = bool(correct_ids) and selected_ids == correct_ids
                elif row["qtype"] == "SHORT":
                    accepted = set()
                    cur.execute(
                        """
                        SELECT model_answer AS answer
                        FROM short_answer_question WHERE question_id = %s
                        UNION
                        SELECT answer_text AS answer
                        FROM accepted_answer WHERE question_id = %s
                        """,
                        (row["question_id"], row["question_id"])
                    )
                    for answer_row in cur.fetchall():
                        accepted.add(" ".join((answer_row["answer"] or "").casefold().split()))
                    submitted = " ".join((row["answer_text"] or "").casefold().split())
                    correct = bool(submitted) and submitted in accepted
                else:
                    continue

                score = row["points"] if correct else Decimal("0")
                cur.execute(
                    "UPDATE attempt SET is_correct = %s, final_score = %s "
                    "WHERE attempt_id = %s AND final_score IS NULL",
                    (1 if correct else 0, score, row["attempt_id"])
                )
                if cur.rowcount:
                    graded_count += 1

            result = _recalculate_submission(cur, submission_id)
        conn.commit()
        flash(f"Automatically graded {graded_count} objective attempt(s). "
              "Essay questions still require teacher review.", "success")
        return redirect(url_for("analytics.review_submission",
                                submission_id=submission_id))
    except Exception:
        conn.rollback()
        current_app.logger.exception("Objective auto-grading failed")
        flash("Automatic grading failed. No partial changes were saved.", "danger")
        return redirect(url_for("analytics.review_submission",
                                submission_id=submission_id))
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Optional AI essay-score suggestion. It never publishes a final grade.
# ---------------------------------------------------------------------------

@analytics_bp.post("/teacher/grading/ai-suggest/<int:attempt_id>")
@_role_required("teacher")
def ai_suggest_score(attempt_id):
    if not _check_csrf():
        return redirect(request.referrer or url_for("analytics.teacher_grading"))
    user = _user()
    grader = current_app.config.get("SCHOLA_AI_GRADE")
    if not callable(grader):
        flash("AI grading is not configured. Connect Badreddine's AI helper "
              "through SCHOLA_AI_GRADE.", "warning")
        return redirect(request.referrer or url_for("analytics.teacher_grading"))

    conn = _db()
    try:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT at.attempt_id, at.submission_id, at.answer_text,
                       q.question_text, q.grading_rubric, q.points
                FROM attempt at
                JOIN question q ON q.question_id = at.question_id
                JOIN essay_question eq ON eq.question_id = q.question_id
                JOIN submission s ON s.submission_id = at.submission_id
                JOIN assignment a ON a.assign_id = s.assign_id
                JOIN course c ON c.course_id = a.course_id
                WHERE at.attempt_id = %s AND c.teacher_id = %s
                """,
                (attempt_id, user["per_id"])
            )
            row = cur.fetchone()
            if not row:
                flash("Attempt not found or not authorized.", "danger")
                return redirect(url_for("analytics.teacher_grading"))

        suggestion = grader(
            row["question_text"], row["answer_text"] or "",
            row["grading_rubric"] or "", row["points"]
        )
        score = _valid_score(suggestion, row["points"])
        if score is None:
            raise ValueError("AI helper returned an invalid score")

        with conn.cursor() as cur:
            cur.execute(
                "UPDATE attempt SET ai_score = %s WHERE attempt_id = %s",
                (score, attempt_id)
            )
        conn.commit()
        flash(f"AI suggested {score}/{row['points']}. Review and enter the "
              "teacher's final score separately.", "success")
        return redirect(url_for("analytics.review_submission",
                                submission_id=row["submission_id"]))
    except Exception:
        conn.rollback()
        current_app.logger.exception("AI score suggestion failed")
        flash("Could not generate an AI suggestion.", "danger")
        return redirect(request.referrer or url_for("analytics.teacher_grading"))
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Teacher publishes course final grade (0-100) on enrollment.
# No weighting formula is assumed by this module.
# ---------------------------------------------------------------------------

@analytics_bp.post("/teacher/grading/enrollment/<int:enrollment_id>")
@_role_required("teacher")
def publish_course_grade(enrollment_id):
    if not _check_csrf():
        return redirect(request.referrer or url_for("analytics.teacher_grading"))
    user = _user()
    score = _valid_score(request.form.get("final_grade"), 100)
    if score is None:
        flash("Course grade must be between 0 and 100.", "danger")
        return redirect(request.referrer or url_for("analytics.teacher_grading"))

    conn = _db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE enrollment e
                SET final_grade = %s
                FROM course c
                WHERE e.enrollment_id = %s
                  AND c.course_id = e.course_id
                  AND c.teacher_id = %s
                """,
                (score, enrollment_id, user["per_id"])
            )
            if cur.rowcount != 1:
                conn.rollback()
                flash("Enrollment not found or not authorized.", "danger")
                return redirect(url_for("analytics.teacher_grading"))
        conn.commit()
        flash("Final course grade saved.", "success")
        return redirect(request.referrer or url_for("analytics.teacher_grading"))
    except Exception:
        conn.rollback()
        current_app.logger.exception("Could not publish course grade")
        flash("Could not save the course grade.", "danger")
        return redirect(request.referrer or url_for("analytics.teacher_grading"))
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Student grades: only the logged-in student's records are returned.
# ---------------------------------------------------------------------------

@analytics_bp.get("/student/grades")
@_role_required("student")
def student_grades():
    user = _user()
    conn = _db()
    try:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT e.enrollment_id, e.final_grade, e.status AS enrollment_status,
                       c.course_id, c.semester, c.year, c.section,
                       cc.code, cc.title AS course_title,
                       COUNT(DISTINCT s.submission_id) AS assignment_count,
                       COUNT(DISTINCT s.submission_id)
                           FILTER (WHERE s.status = 'Graded') AS graded_count
                FROM enrollment e
                JOIN course c ON c.course_id = e.course_id
                JOIN course_catalog cc ON cc.code = c.code
                LEFT JOIN submission s ON s.enrollment_id = e.enrollment_id
                WHERE e.student_id = %s
                GROUP BY e.enrollment_id, c.course_id, c.semester, c.year,
                         c.section, cc.code, cc.title
                ORDER BY c.year DESC, c.semester, cc.code
                """,
                (user["per_id"],)
            )
            courses = cur.fetchall()

            cur.execute(
                """
                SELECT s.submission_id, s.status, s.final_score, s.ai_score,
                       a.title AS assignment_title, a.maximum_score,
                       cc.code, cc.title AS course_title
                FROM submission s
                JOIN assignment a ON a.assign_id = s.assign_id
                JOIN enrollment e ON e.enrollment_id = s.enrollment_id
                JOIN course c ON c.course_id = e.course_id
                JOIN course_catalog cc ON cc.code = c.code
                WHERE e.student_id = %s
                ORDER BY a.due_at DESC, a.assign_id DESC
                """,
                (user["per_id"],)
            )
            submissions = cur.fetchall()
        return render_template("student/grades.html",
                               courses=courses, submissions=submissions)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Analytics calculation and timestamped snapshots.
# Metric definition:
# - number_of_attempts: all attempt rows in scope.
# - average_score: mean percentage of question points for scored attempts.
# - success_rate: percentage of scored attempts earning at least 50% of
#   that question's points. Zero-point questions are excluded from rates.
# ---------------------------------------------------------------------------

def _snapshot(cur, table, id_col, entity_id, where_sql, params, snapshot_id_col):
    # Table names and SQL fragments are internal constants, never request data.
    cur.execute(f"LOCK TABLE {table} IN EXCLUSIVE MODE")
    cur.execute(
        f"""
        INSERT INTO {table}
            ({snapshot_id_col}, {id_col}, average_score, success_rate,
             number_of_attempts, generated_at)
        SELECT
            COALESCE((SELECT MAX({snapshot_id_col}) FROM {table}), 0) + 1,
            %s,
            AVG(100.0 * at.final_score / NULLIF(q.points, 0))
                FILTER (WHERE at.final_score IS NOT NULL AND q.points > 0),
            100.0 * COUNT(*) FILTER (
                WHERE at.final_score IS NOT NULL AND q.points > 0
                  AND at.final_score >= q.points * 0.5
            ) / NULLIF(COUNT(*) FILTER (
                WHERE at.final_score IS NOT NULL AND q.points > 0
            ), 0),
            COUNT(at.attempt_id),
            %s
        FROM attempt at
        JOIN question q ON q.question_id = at.question_id
        JOIN submission s ON s.submission_id = at.submission_id
        JOIN assignment a ON a.assign_id = s.assign_id
        WHERE {where_sql}
        RETURNING {snapshot_id_col}
        """,
        (entity_id, datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f"), *params)
    )
    return cur.fetchone()[snapshot_id_col]


def _generate_course_snapshots(cur, course_id):
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")
    created = {}

    # Course
    created["course"] = _snapshot(
        cur, "course_statistics", "course_id", course_id,
        "a.course_id = %s", (course_id,), "course_stat_id"
    )

    # Every assignment in the course
    cur.execute("SELECT assign_id FROM assignment WHERE course_id = %s ORDER BY assign_id",
                (course_id,))
    assignment_ids = [r["assign_id"] for r in cur.fetchall()]
    created["assignments"] = []
    for aid in assignment_ids:
        created["assignments"].append(_snapshot(
            cur, "assignment_statistics", "assign_id", aid,
            "a.assign_id = %s", (aid,), "assign_stat_id"
        ))

    # Modules and questions attached to those assignments
    cur.execute(
        """
        SELECT m.module_id
        FROM module m WHERE m.course_id = %s ORDER BY m.module_id
        """, (course_id,)
    )
    module_ids = [r["module_id"] for r in cur.fetchall()]
    created["modules"] = []
    for mid in module_ids:
        created["modules"].append(_snapshot(
            cur, "module_statistics", "module_id", mid,
            """
            a.assign_id IN (
                SELECT ma.assign_id
                FROM module_assignment ma
                JOIN assignment ax ON ax.assign_id = ma.assign_id
                WHERE ma.module_id = %s AND ax.course_id = %s
            )
            """,
            (mid, course_id), "module_stat_id"
        ))

    cur.execute(
        """
        SELECT DISTINCT aq.question_id
        FROM assignment_question aq
        JOIN assignment a ON a.assign_id = aq.assign_id
        WHERE a.course_id = %s ORDER BY aq.question_id
        """,
        (course_id,)
    )
    question_ids = [r["question_id"] for r in cur.fetchall()]
    created["questions"] = []
    for qid in question_ids:
        created["questions"].append(_snapshot(
            cur, "question_statistics", "question_id", qid,
            "at.question_id = %s AND a.course_id = %s",
            (qid, course_id), "question_stat_id"
        ))
    return created


@analytics_bp.get("/teacher/analytics")
@_role_required("teacher")
def teacher_analytics():
    user = _user()
    conn = _db()
    try:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT c.course_id, cc.code, cc.title AS course_title,
                       c.semester, c.year, c.section
                FROM course c
                JOIN course_catalog cc ON cc.code = c.code
                WHERE c.teacher_id = %s
                ORDER BY c.year DESC, c.semester, cc.code
                """,
                (user["per_id"],)
            )
            courses = cur.fetchall()

            cur.execute(
                """
                SELECT DISTINCT ON (cs.course_id)
                       cs.course_id, cs.average_score, cs.success_rate,
                       cs.number_of_attempts, cs.generated_at,
                       cc.code, cc.title AS course_title
                FROM course_statistics cs
                JOIN course c ON c.course_id = cs.course_id
                JOIN course_catalog cc ON cc.code = c.code
                WHERE c.teacher_id = %s
                ORDER BY cs.course_id, cs.generated_at DESC
                """,
                (user["per_id"],)
            )
            snapshots = cur.fetchall()

            cur.execute(
                """
                SELECT q.question_id, q.question_text, q.difficulty,
                       qs.average_score, qs.success_rate, qs.number_of_attempts,
                       cc.code, cc.title AS course_title
                FROM question_statistics qs
                JOIN question q ON q.question_id = qs.question_id
                JOIN assignment_question aq ON aq.question_id = q.question_id
                JOIN assignment a ON a.assign_id = aq.assign_id
                JOIN course c ON c.course_id = a.course_id
                JOIN course_catalog cc ON cc.code = c.code
                WHERE c.teacher_id = %s
                  AND qs.generated_at = (
                    SELECT MAX(qs2.generated_at)
                    FROM question_statistics qs2
                    WHERE qs2.question_id = qs.question_id
                  )
                ORDER BY qs.success_rate ASC NULLS FIRST
                LIMIT 10
                """,
                (user["per_id"],)
            )
            difficult_questions = cur.fetchall()
        return render_template(
            "teacher/analytics.html", courses=courses,
            snapshots=snapshots, difficult_questions=difficult_questions
        )
    finally:
        conn.close()


@analytics_bp.post("/teacher/analytics/generate/<int:course_id>")
@_role_required("teacher")
def generate_analytics(course_id):
    if not _check_csrf():
        return redirect(url_for("analytics.teacher_analytics"))
    user = _user()
    conn = _db()
    try:
        with conn.cursor(row_factory=dict_row) as cur:
            course = _teacher_course(cur, user["per_id"], course_id)
            if not course:
                flash("Course not found or not assigned to you.", "danger")
                return redirect(url_for("analytics.teacher_analytics"))
            created = _generate_course_snapshots(cur, course_id)
        conn.commit()
        flash(
            "Statistics generated: 1 course, "
            f"{len(created['modules'])} modules, "
            f"{len(created['assignments'])} assignments and "
            f"{len(created['questions'])} questions.",
            "success"
        )
        return redirect(url_for("analytics.teacher_analytics"))
    except Exception:
        conn.rollback()
        current_app.logger.exception("Analytics snapshot generation failed")
        flash("Could not generate statistics. No partial snapshots were saved.",
              "danger")
        return redirect(url_for("analytics.teacher_analytics"))
    finally:
        conn.close()
