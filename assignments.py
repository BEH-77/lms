"""Teacher question bank and assignment management for Schola.

This module follows the approved 34-table PostgreSQL schema. Register
``assignments.bp`` with the Flask app. It expects DATABASE_URL in the Flask
configuration or environment and ``session['per_id']`` plus
``session['role'] == 'teacher'`` from the shared authentication module.
"""

from __future__ import annotations

import os
import secrets
from decimal import Decimal, InvalidOperation
from datetime import datetime
from functools import wraps

import psycopg
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for

bp = Blueprint("assignments", __name__)

QUESTION_TYPES = {"mcq", "short_answer", "essay"}
DIFFICULTIES = {"Easy", "Medium", "Hard"}
ASSIGNMENT_TYPES = {"Quiz", "Homework", "Case", "Project"}
ASSIGNMENT_STATUSES = {"Draft", "Published", "Archived"}


def _connect():
    dsn = current_app.config.get("DATABASE_URL") or os.getenv("DATABASE_URL")
    if not dsn:
        raise RuntimeError("Set DATABASE_URL in the Flask configuration or environment.")
    return psycopg.connect(dsn)


def _teacher_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("role") != "teacher" or session.get("per_id") is None:
            flash("Please sign in with a teacher account to continue.", "warning")
            return redirect(url_for("auth.login"))
        session.setdefault("assignments_csrf", secrets.token_urlsafe(32))
        return view(*args, **kwargs)

    return wrapped


def _verify_csrf():
    supplied = request.form.get("csrf_token", "")
    expected = session.get("assignments_csrf", "")
    if not expected or not secrets.compare_digest(supplied, expected):
        abort(400, description="The form expired. Reload the page and try again.")


def _next_id(cur, table: str, column: str) -> int:
    # The schema uses INT PRIMARY KEY columns rather than generated identities.
    # A transaction advisory lock keeps MAX(id)+1 allocation safe across writers.
    if (table, column) not in {
        ("question", "question_id"), ("mcq_question", "question_id"),
        ("short_answer_question", "question_id"), ("essay_question", "question_id"),
        ("question_option", "option_id"), ("accepted_answer", "accepted_answer_id"),
        ("assignment", "assign_id"),
    }:
        raise ValueError("Unsupported key allocation")
    cur.execute("SELECT pg_advisory_xact_lock(%s)", (472341,))
    cur.execute(f"SELECT COALESCE(MAX({column}), 0) + 1 FROM {table}")
    return cur.fetchone()[0]


def _teacher_courses(cur, teacher_id: int):
    cur.execute(
        """SELECT c.course_id, cc.code, cc.title, c.semester, c.year, c.section
           FROM course AS c JOIN course_catalog AS cc ON cc.code = c.code
           WHERE c.teacher_id = %s AND c.is_archived = 0
           ORDER BY c.year DESC, c.semester, cc.code, c.section""",
        (teacher_id,),
    )
    return cur.fetchall()


def _parse_points(value: str) -> Decimal:
    try:
        points = Decimal(value)
    except (InvalidOperation, TypeError):
        raise ValueError("Enter valid numeric points.") from None
    if not points.is_finite() or points < 0 or points > Decimal("9999.99"):
        raise ValueError("Points must be between 0 and 9999.99.")
    return points.quantize(Decimal("0.01"))


def _question_form_data(form):
    question_type = form.get("question_type", "").strip()
    difficulty = form.get("difficulty", "").strip()
    text = form.get("question_text", "").strip()
    if question_type not in QUESTION_TYPES:
        raise ValueError("Choose a supported question type.")
    if difficulty not in DIFFICULTIES:
        raise ValueError("Choose a difficulty level.")
    if not text or len(text) > 2000:
        raise ValueError("Question text is required and must be at most 2,000 characters.")
    points = _parse_points(form.get("points", ""))
    rubric = form.get("grading_rubric", "").strip() or None
    if rubric and len(rubric) > 1000:
        raise ValueError("The grading rubric must be at most 1,000 characters.")
    return question_type, difficulty, text, points, rubric


def _save_question(cur, teacher_id: int, form) -> int:
    question_type, difficulty, text, points, rubric = _question_form_data(form)
    question_id = _next_id(cur, "question", "question_id")
    cur.execute(
        """INSERT INTO question
           (question_id, author_teacher_id, question_text, difficulty, points, grading_rubric)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (question_id, teacher_id, text, difficulty, points, rubric),
    )

    if question_type == "mcq":
        multiple = 1 if form.get("allows_multiple_answers") == "1" else 0
        labels = form.getlist("option_label[]")
        options = form.getlist("option_text[]")
        correct = set(form.getlist("correct_options"))
        cleaned = [(label.strip().upper(), option.strip()) for label, option in zip(labels, options)]
        cleaned = [(label, option) for label, option in cleaned if label or option]
        if len(cleaned) < 2 or any(not label or not option for label, option in cleaned):
            raise ValueError("An MCQ needs at least two labeled, non-empty options.")
        if len({label for label, _ in cleaned}) != len(cleaned):
            raise ValueError("MCQ option labels must be unique.")
        if not correct or not correct.issubset({label for label, _ in cleaned}):
            raise ValueError("Select at least one correct option.")
        if not multiple and len(correct) != 1:
            raise ValueError("A single-answer MCQ must have exactly one correct option.")
        cur.execute("INSERT INTO mcq_question (question_id, allows_multiple_answers) VALUES (%s, %s)", (question_id, multiple))
        for label, option in cleaned:
            option_id = _next_id(cur, "question_option", "option_id")
            cur.execute(
                """INSERT INTO question_option
                   (option_id, question_id, option_label, option_text, is_correct)
                   VALUES (%s, %s, %s, %s, %s)""",
                (option_id, question_id, label, option, int(label in correct)),
            )
    elif question_type == "short_answer":
        model_answer = form.get("model_answer", "").strip()
        accepted = [line.strip() for field in form.getlist("accepted_answer[]") for line in field.splitlines() if line.strip()]
        if not model_answer or len(model_answer) > 2000:
            raise ValueError("Provide a model answer of at most 2,000 characters.")
        if any(len(a) > 500 for a in accepted):
            raise ValueError("Each accepted alternative must be at most 500 characters.")
        cur.execute("INSERT INTO short_answer_question (question_id, model_answer) VALUES (%s, %s)", (question_id, model_answer))
        for answer in dict.fromkeys(accepted):
            answer_id = _next_id(cur, "accepted_answer", "accepted_answer_id")
            cur.execute(
                "INSERT INTO accepted_answer (accepted_answer_id, question_id, answer_text) VALUES (%s, %s, %s)",
                (answer_id, question_id, answer),
            )
    else:
        minimum = _optional_word_limit(form.get("min_words", ""), "Minimum")
        maximum = _optional_word_limit(form.get("max_words", ""), "Maximum")
        if minimum is not None and maximum is not None and maximum < minimum:
            raise ValueError("Maximum words must be at least the minimum word count.")
        cur.execute("INSERT INTO essay_question (question_id, min_words, max_words) VALUES (%s, %s, %s)", (question_id, minimum, maximum))
    return question_id


def _optional_word_limit(raw: str, label: str):
    raw = raw.strip()
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{label} word limit must be a whole number.") from None
    if value < 0 or value > 32767:
        raise ValueError(f"{label} word limit must be from 0 to 32767.")
    return value


def _save_assignment(cur, teacher_id: int, form, assignment_id=None):
    course_id = int(form.get("course_id", ""))
    module_id = form.get("module_id", "").strip()
    module_id = int(module_id) if module_id else None
    title = form.get("title", "").strip()
    description = form.get("description", "").strip() or None
    due_input = form.get("due_at", "").strip()
    kind = form.get("type", "").strip()
    status = form.get("status", "Draft").strip()
    maximum_score = _parse_points(form.get("maximum_score", ""))
    question_ids = list(dict.fromkeys(int(value) for value in form.getlist("question_ids") if value))
    if not title or len(title) > 100:
        raise ValueError("Assignment title is required and must be at most 100 characters.")
    if description and len(description) > 500:
        raise ValueError("Description must be at most 500 characters.")
    if kind not in ASSIGNMENT_TYPES or status not in ASSIGNMENT_STATUSES - {"Archived"}:
        raise ValueError("Choose a valid assignment type and status.")
    try:
        due_at = datetime.fromisoformat(due_input).strftime("%Y-%m-%d %H:%M:%S.%f")
    except ValueError:
        raise ValueError("Enter a valid due date and time.") from None

    cur.execute("SELECT 1 FROM course WHERE course_id = %s AND teacher_id = %s AND is_archived = 0", (course_id, teacher_id))
    if cur.fetchone() is None:
        raise ValueError("Choose an active course assigned to you.")
    if module_id is not None:
        cur.execute("SELECT 1 FROM module WHERE module_id = %s AND course_id = %s", (module_id, course_id))
        if cur.fetchone() is None:
            raise ValueError("The selected module does not belong to this course.")
    if question_ids:
        try:
            positions = {qid: int(form.get(f"position_{qid}", str(index))) for index, qid in enumerate(question_ids, 1)}
        except ValueError:
            raise ValueError("Question order must use whole numbers.") from None
        if any(pos < 1 or pos > 32767 for pos in positions.values()) or len(set(positions.values())) != len(positions):
            raise ValueError("Selected question order values must be unique positive numbers.")
        question_ids.sort(key=lambda qid: positions[qid])
    cur.execute("SELECT question_id, points FROM question WHERE author_teacher_id = %s AND question_id = ANY(%s)", (teacher_id, question_ids))
    owned = cur.fetchall() if question_ids else []
    if len(owned) != len(question_ids):
        raise ValueError("Assignments can only include questions from your question bank.")
    if status == "Published":
        if not question_ids:
            raise ValueError("Add at least one question before publishing.")
        if sum((Decimal(str(row[1])) for row in owned), Decimal("0")) != maximum_score:
            raise ValueError("Maximum score must equal the sum of the selected question points before publishing.")

    if assignment_id is None:
        assignment_id = _next_id(cur, "assignment", "assign_id")
        cur.execute(
            """INSERT INTO assignment
               (assign_id, course_id, title, description, due_at, maximum_score, type, status)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
            (assignment_id, course_id, title, description, due_at, maximum_score, kind, status),
        )
    else:
        cur.execute(
            """UPDATE assignment SET course_id = %s, title = %s, description = %s,
                      due_at = %s, maximum_score = %s, type = %s, status = %s
               WHERE assign_id = %s""",
            (course_id, title, description, due_at, maximum_score, kind, status, assignment_id),
        )
        cur.execute("DELETE FROM module_assignment WHERE assign_id = %s", (assignment_id,))
        cur.execute("DELETE FROM assignment_question WHERE assign_id = %s", (assignment_id,))
    if module_id is not None:
        cur.execute("INSERT INTO module_assignment (assign_id, module_id) VALUES (%s, %s)", (assignment_id, module_id))
    for position, question_id in enumerate(question_ids, 1):
        cur.execute(
            "INSERT INTO assignment_question (assign_id, question_id, position) VALUES (%s, %s, %s)",
            (assignment_id, question_id, position),
        )
    return assignment_id, title, status


@bp.get("/teacher/questions")
@_teacher_required
def questions():
    teacher_id = int(session["per_id"])
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT q.question_id, q.question_text, q.difficulty, q.points,
                      CASE WHEN m.question_id IS NOT NULL THEN 'MCQ'
                           WHEN sa.question_id IS NOT NULL THEN 'Short answer'
                           WHEN e.question_id IS NOT NULL THEN 'Essay' END AS question_type,
                      COUNT(aq.assign_id) AS assignment_count
               FROM question AS q
               LEFT JOIN mcq_question AS m ON m.question_id = q.question_id
               LEFT JOIN short_answer_question AS sa ON sa.question_id = q.question_id
               LEFT JOIN essay_question AS e ON e.question_id = q.question_id
               LEFT JOIN assignment_question AS aq ON aq.question_id = q.question_id
               WHERE q.author_teacher_id = %s
               GROUP BY q.question_id, q.question_text, q.difficulty, q.points,
                        m.question_id, sa.question_id, e.question_id
               ORDER BY q.question_id DESC""",
            (teacher_id,),
        )
        rows = cur.fetchall()
    return render_template("teacher/questions.html", questions=rows, csrf_token=session["assignments_csrf"])


@bp.post("/teacher/questions")
@_teacher_required
def create_question():
    _verify_csrf()
    teacher_id = int(session["per_id"])
    try:
        with _connect() as conn, conn.cursor() as cur:
            question_id = _save_question(cur, teacher_id, request.form)
        flash(f"Question #{question_id} was added to your question bank.", "success")
    except (ValueError, psycopg.Error, RuntimeError) as exc:
        flash(str(exc) if isinstance(exc, ValueError) else "The question could not be saved. Check the form values and database connection.", "error")
    return redirect(url_for("assignments.questions"))


@bp.get("/teacher/assignments")
@_teacher_required
def assignments():
    teacher_id = int(session["per_id"])
    with _connect() as conn, conn.cursor() as cur:
        courses = _teacher_courses(cur, teacher_id)
        cur.execute(
            """SELECT m.module_id, m.course_id, m.title
               FROM module AS m JOIN course AS c ON c.course_id = m.course_id
               WHERE c.teacher_id = %s AND c.is_archived = 0
               ORDER BY c.course_id, m.module_id""",
            (teacher_id,),
        )
        modules = cur.fetchall()
        cur.execute(
            """SELECT a.assign_id, a.title, cc.code, cc.title, c.semester, c.year,
                      c.section, a.type, a.status, a.due_at, a.maximum_score,
                      COUNT(aq.question_id) AS question_count,
                      STRING_AGG(DISTINCT m.title, ', ' ORDER BY m.title) AS module_titles
               FROM assignment AS a
               JOIN course AS c ON c.course_id = a.course_id
               JOIN course_catalog AS cc ON cc.code = c.code
               LEFT JOIN module_assignment AS ma ON ma.assign_id = a.assign_id
               LEFT JOIN module AS m ON m.module_id = ma.module_id
               LEFT JOIN assignment_question AS aq ON aq.assign_id = a.assign_id
               WHERE c.teacher_id = %s
               GROUP BY a.assign_id, a.title, cc.code, cc.title, c.semester, c.year,
                        c.section, a.type, a.status, a.due_at, a.maximum_score
               ORDER BY a.assign_id DESC""",
            (teacher_id,),
        )
        assignment_rows = cur.fetchall()
        cur.execute(
            """SELECT q.question_id, q.question_text, q.difficulty, q.points,
                      CASE WHEN m.question_id IS NOT NULL THEN 'MCQ'
                           WHEN sa.question_id IS NOT NULL THEN 'Short answer'
                           WHEN e.question_id IS NOT NULL THEN 'Essay' END AS question_type
               FROM question AS q
               LEFT JOIN mcq_question AS m ON m.question_id = q.question_id
               LEFT JOIN short_answer_question AS sa ON sa.question_id = q.question_id
               LEFT JOIN essay_question AS e ON e.question_id = q.question_id
               WHERE q.author_teacher_id = %s
               ORDER BY q.question_id DESC""",
            (teacher_id,),
        )
        question_rows = cur.fetchall()
    return render_template(
        "teacher/assignments.html", assignments=assignment_rows,
        courses=courses, modules=modules, questions=question_rows,
        assignment_types=sorted(ASSIGNMENT_TYPES), csrf_token=session["assignments_csrf"],
    )


@bp.post("/teacher/assignments")
@_teacher_required
def create_assignment():
    _verify_csrf()
    teacher_id = int(session["per_id"])
    try:
        with _connect() as conn, conn.cursor() as cur:
            assign_id, title, status = _save_assignment(cur, teacher_id, request.form)
        flash(f"Assignment '{title}' was created as {status.lower()}.", "success")
    except (ValueError, psycopg.Error, RuntimeError) as exc:
        flash(str(exc) if isinstance(exc, ValueError) else "The assignment could not be saved. Check the form values and database connection.", "error")
    return redirect(url_for("assignments.assignments"))


@bp.get("/teacher/assignments/<int:assignment_id>/edit")
@_teacher_required
def edit_assignment(assignment_id):
    teacher_id = int(session["per_id"])
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT a.assign_id, a.course_id, a.title, a.description, a.due_at,
                      a.maximum_score, a.type, a.status, ma.module_id
               FROM assignment AS a JOIN course AS c ON c.course_id = a.course_id
               LEFT JOIN module_assignment AS ma ON ma.assign_id = a.assign_id
               WHERE a.assign_id = %s AND c.teacher_id = %s AND a.status = 'Draft'""",
            (assignment_id, teacher_id),
        )
        assignment_row = cur.fetchone()
        if assignment_row is None:
            flash("Only your draft assignments can be edited.", "warning")
            return redirect(url_for("assignments.assignments"))
        cur.execute("SELECT question_id, position FROM assignment_question WHERE assign_id = %s ORDER BY position", (assignment_id,))
        selected_questions = dict(cur.fetchall())
        courses = _teacher_courses(cur, teacher_id)
        cur.execute(
            """SELECT m.module_id, m.course_id, m.title FROM module AS m
               JOIN course AS c ON c.course_id = m.course_id
               WHERE c.teacher_id = %s AND c.is_archived = 0 ORDER BY c.course_id, m.module_id""",
            (teacher_id,),
        )
        modules = cur.fetchall()
        cur.execute(
            """SELECT q.question_id, q.question_text, q.difficulty, q.points,
                      CASE WHEN m.question_id IS NOT NULL THEN 'MCQ'
                           WHEN sa.question_id IS NOT NULL THEN 'Short answer'
                           WHEN e.question_id IS NOT NULL THEN 'Essay' END
               FROM question AS q LEFT JOIN mcq_question AS m ON m.question_id = q.question_id
               LEFT JOIN short_answer_question AS sa ON sa.question_id = q.question_id
               LEFT JOIN essay_question AS e ON e.question_id = q.question_id
               WHERE q.author_teacher_id = %s ORDER BY q.question_id DESC""",
            (teacher_id,),
        )
        question_rows = cur.fetchall()
        assignment_rows = []
    selected = {
        "id": assignment_row[0], "course_id": assignment_row[1], "title": assignment_row[2],
        "description": assignment_row[3] or "",
        "due_at": datetime.fromisoformat(assignment_row[4]).strftime("%Y-%m-%dT%H:%M:%S"),
        "maximum_score": assignment_row[5], "type": assignment_row[6],
        "status": assignment_row[7], "module_id": assignment_row[8],
    }
    return render_template(
        "teacher/assignments.html", assignments=assignment_rows, courses=courses,
        modules=modules, questions=question_rows, assignment_types=sorted(ASSIGNMENT_TYPES),
        csrf_token=session["assignments_csrf"], editing=selected, selected_questions=selected_questions,
    )


@bp.post("/teacher/assignments/<int:assignment_id>/edit")
@_teacher_required
def update_assignment(assignment_id):
    _verify_csrf()
    teacher_id = int(session["per_id"])
    try:
        with _connect() as conn, conn.cursor() as cur:
            cur.execute(
                """SELECT 1 FROM assignment AS a JOIN course AS c ON c.course_id = a.course_id
                   WHERE a.assign_id = %s AND c.teacher_id = %s AND a.status = 'Draft' FOR UPDATE OF a""",
                (assignment_id, teacher_id),
            )
            if cur.fetchone() is None:
                raise ValueError("Only your draft assignments can be edited.")
            saved_id, title, status = _save_assignment(cur, teacher_id, request.form, assignment_id)
        flash(f"Draft assignment '{title}' was updated.", "success")
    except (ValueError, psycopg.Error, RuntimeError) as exc:
        flash(str(exc) if isinstance(exc, ValueError) else "The draft could not be updated. Check the form values and database connection.", "error")
    return redirect(url_for("assignments.assignments"))
