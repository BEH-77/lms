"""
submissions.py - Student assignments, submissions, attempts and hint requests.

Owner  : Amine Ben Touhami (branch feature/submissions)
Tables : submission, attempt, attempt_selected_option, hint_request,
         hint_request_attempt (read: assignment, assignment_question, question,
         mcq/short/essay subtypes, question_option, accepted_answer, enrollment,
         course, course_catalog, hint)

Shared pieces this module relies on (provided by feature/auth-ai):
    db.get_connection()          -> psycopg 3 connection
    auth.login_required(role)    -> decorator, session holds per_id and role
    base.html                    -> {% block content %}, csrf_token() Jinja helper

Register in app.py:
    from submissions import submissions_bp
    app.register_blueprint(submissions_bp)

Conventions (see docs/submissions.md for the full contract):
  * A submission row with submitted_at IS NULL is an in-progress draft.
    status is then 'Submitted' only because the CHECK constraint allows nothing
    else; the real "handed in" signal is submitted_at IS NOT NULL.
  * An attempt counts toward the grade only when its submission has
    submitted_at IS NOT NULL and attempt.attempted_at <= submission.submitted_at.
    Every other attempt is practice. This module never writes
    submission.final_score, submission.ai_score, attempt.ai_score or
    attempt.final_score, so practice can never change a released grade.
"""
import time
from datetime import datetime

from flask import (Blueprint, abort, flash, redirect, render_template,
                   request, session, url_for)

from auth import login_required
from db import get_connection

submissions_bp = Blueprint("submissions", __name__)

MAX_ANSWER_LENGTH = 2000          # attempt.answer_text is VARCHAR(2000)
MAX_TIME_SPENT = 86400            # seconds; keeps time_spent sane
INACTIVE_ENROLLMENT_STATUSES = {"dropped", "withdrawn", "cancelled", "canceled"}

# Table -> primary-key column, for the MAX()+1 id generator (never user input).
ID_COLUMNS = {
    "submission": "submission_id",
    "attempt": "attempt_id",
    "hint_request": "request_id",
}


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

def now_str():
    """Timestamp in the format required by the CHECK constraints
    ('YYYY-MM-DD HH:MM:SS.ffffff')."""
    return datetime.now().isoformat(sep=" ", timespec="microseconds")


def fmt_score(value):
    if value is None:
        return None
    value = float(value)
    if value == int(value):
        return str(int(value))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def normalize(text):
    return " ".join((text or "").split()).casefold()


def count_words(text):
    return len((text or "").split())


def dict_rows(cur):
    columns = [d[0] for d in cur.description]
    return [dict(zip(columns, row)) for row in cur.fetchall()]


def dict_row(cur):
    row = cur.fetchone()
    if row is None:
        return None
    return dict(zip([d[0] for d in cur.description], row))


def in_clause(values):
    return ", ".join(["%s"] * len(values))


def next_id(cur, table):
    """Next primary key for tables without a sequence. The table lock is held
    until commit so two students cannot receive the same id."""
    column = ID_COLUMNS[table]  # whitelist lookup, not user input
    cur.execute(f"LOCK TABLE {table} IN EXCLUSIVE MODE")
    cur.execute(f"SELECT COALESCE(MAX({column}), 0) + 1 FROM {table}")
    return cur.fetchone()[0]


def time_spent_from(raw):
    try:
        opened = float(raw)
    except (TypeError, ValueError):
        return None
    return max(0, min(MAX_TIME_SPENT, int(time.time() - opened)))


# --------------------------------------------------------------------------
# Access control and loading
# --------------------------------------------------------------------------

def load_assignment(cur, per_id, assign_id):
    """Assignment the student may open: published, and the student is enrolled
    in its course. Anything else is a 404 (does not reveal that it exists)."""
    cur.execute(
        """
        SELECT a.assign_id, a.title, a.description, a.type, a.due_at,
               a.maximum_score, a.status,
               c.course_id, c.is_archived,
               cc.code AS course_code, cc.title AS course_title,
               e.enrollment_id, e.status AS enrollment_status
        FROM assignment a
        JOIN course c          ON c.course_id = a.course_id
        JOIN course_catalog cc ON cc.code = c.code
        JOIN enrollment e      ON e.course_id = c.course_id
        WHERE a.assign_id = %s AND e.student_id = %s
        """,
        (assign_id, per_id),
    )
    row = dict_row(cur)
    if (row is None
            or str(row["status"]).lower() == "draft"
            or str(row["enrollment_status"]).lower() in INACTIVE_ENROLLMENT_STATUSES):
        abort(404)
    return row


def get_submission(cur, enrollment_id, assign_id):
    cur.execute(
        """
        SELECT submission_id, submitted_at, status, final_score
        FROM submission
        WHERE enrollment_id = %s AND assign_id = %s
        """,
        (enrollment_id, assign_id),
    )
    return dict_row(cur)


def get_or_create_submission(cur, assignment):
    submission = get_submission(cur, assignment["enrollment_id"], assignment["assign_id"])
    if submission is not None:
        return submission
    submission_id = next_id(cur, "submission")
    # In-progress draft: submitted_at NULL (the CHECK allows NULL).
    cur.execute(
        """
        INSERT INTO submission (submission_id, enrollment_id, assign_id,
                                submitted_at, status, ai_score, final_score)
        VALUES (%s, %s, %s, NULL, 'Submitted', NULL, NULL)
        """,
        (submission_id, assignment["enrollment_id"], assignment["assign_id"]),
    )
    return get_submission(cur, assignment["enrollment_id"], assignment["assign_id"])


def past_due(assignment):
    return now_str() > assignment["due_at"]


def get_mode(assignment, submission):
    """open     - graded draft, answers saved, no feedback
       locked   - handed in before the deadline, read-only, no feedback
       practice - deadline passed or grade released: feedback + hints, attempts
                  never touch the grade
    """
    if past_due(assignment) or (submission and submission["status"] == "Graded"):
        return "practice"
    if submission and submission["submitted_at"]:
        return "locked"
    return "open"


def load_questions(cur, assign_id):
    """Questions of the assignment in order, with subtype data and options.
    The result carries is_correct for server-side checking only; templates
    receive it only when solutions may be revealed."""
    cur.execute(
        """
        SELECT q.question_id, q.question_text, q.difficulty, q.points,
               aq.position,
               CASE WHEN m.question_id  IS NOT NULL THEN 'mcq'
                    WHEN s.question_id  IS NOT NULL THEN 'short'
                    WHEN es.question_id IS NOT NULL THEN 'essay'
                    ELSE 'unknown' END AS qtype,
               m.allows_multiple_answers, es.min_words, es.max_words
        FROM assignment_question aq
        JOIN question q ON q.question_id = aq.question_id
        LEFT JOIN mcq_question m           ON m.question_id  = q.question_id
        LEFT JOIN short_answer_question s  ON s.question_id  = q.question_id
        LEFT JOIN essay_question es        ON es.question_id = q.question_id
        WHERE aq.assign_id = %s
        ORDER BY aq.position
        """,
        (assign_id,),
    )
    questions = dict_rows(cur)
    for q in questions:
        q["options"] = []
    mcq_ids = [q["question_id"] for q in questions if q["qtype"] == "mcq"]
    if mcq_ids:
        cur.execute(
            f"""
            SELECT option_id, question_id, option_label, option_text, is_correct
            FROM question_option
            WHERE question_id IN ({in_clause(mcq_ids)})
            ORDER BY question_id, option_label
            """,
            mcq_ids,
        )
        by_question = {q["question_id"]: q for q in questions}
        for option in dict_rows(cur):
            by_question[option["question_id"]]["options"].append(option)
    return questions


def latest_attempt(cur, submission_id, question_id):
    cur.execute(
        """
        SELECT attempt_id, attempt_number, answer_text, is_correct, attempted_at
        FROM attempt
        WHERE submission_id = %s AND question_id = %s
        ORDER BY attempt_number DESC
        LIMIT 1
        """,
        (submission_id, question_id),
    )
    return dict_row(cur)


def selected_option_ids(cur, attempt_id):
    cur.execute("SELECT option_id FROM attempt_selected_option WHERE attempt_id = %s",
                (attempt_id,))
    return {row[0] for row in cur.fetchall()}


# --------------------------------------------------------------------------
# Answer parsing, checking and storing
# --------------------------------------------------------------------------

def parse_answers(questions, form, only_qid=None):
    """Read and validate answers from the form (no database writes).
    Returns ({question_id: {"text": str|None, "options": [ids]}}, [errors]).
    Blank answers are skipped unless a single question was explicitly checked."""
    answers, errors = {}, []
    for q in questions:
        qid = q["question_id"]
        if only_qid is not None and qid != only_qid:
            continue
        label = f"Question {q['position']}"
        field = f"q_{qid}"

        if q["qtype"] == "mcq":
            raw = form.getlist(field)
            if not raw:
                if only_qid is not None:
                    errors.append(f"{label}: choose an answer first.")
                continue
            valid = {o["option_id"] for o in q["options"]}
            try:
                chosen = sorted({int(v) for v in raw})
            except ValueError:
                errors.append(f"{label}: invalid option.")
                continue
            if any(c not in valid for c in chosen):
                errors.append(f"{label}: invalid option.")
                continue
            if len(chosen) > 1 and not q["allows_multiple_answers"]:
                errors.append(f"{label}: only one answer is allowed.")
                continue
            answers[qid] = {"text": None, "options": chosen}

        elif q["qtype"] in ("short", "essay"):
            text = (form.get(field) or "").strip()
            if not text:
                if only_qid is not None:
                    errors.append(f"{label}: write an answer first.")
                continue
            if len(text) > MAX_ANSWER_LENGTH:
                errors.append(f"{label}: the answer is longer than {MAX_ANSWER_LENGTH} characters.")
                continue
            if q["qtype"] == "essay" and q["max_words"] and count_words(text) > q["max_words"]:
                errors.append(f"{label}: the essay exceeds {q['max_words']} words.")
                continue
            answers[qid] = {"text": text, "options": []}
    return answers, errors


def evaluate(cur, question, answer):
    """1 / 0 for objective questions, None for essays (reviewed by a teacher)."""
    qid = question["question_id"]
    if question["qtype"] == "mcq":
        correct = {o["option_id"] for o in question["options"] if o["is_correct"] == 1}
        return 1 if correct and set(answer["options"]) == correct else 0
    if question["qtype"] == "short":
        cur.execute("SELECT answer_text FROM accepted_answer WHERE question_id = %s", (qid,))
        accepted = {normalize(row[0]) for row in cur.fetchall()}
        if not accepted:  # no alternatives defined: fall back to the model answer
            cur.execute("SELECT model_answer FROM short_answer_question WHERE question_id = %s",
                        (qid,))
            row = cur.fetchone()
            accepted = {normalize(row[0])} if row else set()
        return 1 if normalize(answer["text"]) in accepted else 0
    return None


def store_attempt(cur, submission_id, question, answer, time_spent):
    """Insert a new attempt unless the answer equals the latest one.
    Returns (attempt_row, created)."""
    qid = question["question_id"]
    last = latest_attempt(cur, submission_id, qid)
    if last is not None:
        if question["qtype"] == "mcq":
            same = selected_option_ids(cur, last["attempt_id"]) == set(answer["options"])
        else:
            same = (last["answer_text"] or "") == answer["text"]
        if same:
            return last, False

    attempt_id = next_id(cur, "attempt")
    number = (last["attempt_number"] if last else 0) + 1
    is_correct = evaluate(cur, question, answer)
    attempted_at = now_str()
    cur.execute(
        """
        INSERT INTO attempt (attempt_id, submission_id, question_id, attempt_number,
                             answer_text, is_correct, ai_score, final_score,
                             time_spent, attempted_at)
        VALUES (%s, %s, %s, %s, %s, %s, NULL, NULL, %s, %s)
        """,
        (attempt_id, submission_id, qid, number, answer["text"], is_correct,
         time_spent, attempted_at),
    )
    for option_id in answer["options"]:
        cur.execute(
            "INSERT INTO attempt_selected_option (attempt_id, option_id) VALUES (%s, %s)",
            (attempt_id, option_id),
        )
    return {"attempt_id": attempt_id, "attempt_number": number,
            "answer_text": answer["text"], "is_correct": is_correct,
            "attempted_at": attempted_at}, True


def next_hint(cur, submission_id, question_id):
    """Lowest-level approved hint of the question not yet shown in this submission."""
    cur.execute(
        """
        SELECT h.hint_id, h.hint_level, h.content
        FROM hint h
        WHERE h.question_id = %s
          AND h.hint_id NOT IN (SELECT hint_id FROM hint_request WHERE submission_id = %s)
        ORDER BY h.hint_level, h.hint_id
        LIMIT 1
        """,
        (question_id, submission_id),
    )
    return dict_row(cur)


# --------------------------------------------------------------------------
# Assignments list
# --------------------------------------------------------------------------

@submissions_bp.route("/student/assignments")
@login_required("student")
def student_assignments():
    per_id = session["per_id"]
    course_filter = request.args.get("course_id", type=int)

    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT a.assign_id, a.title, a.type, a.due_at, a.maximum_score,
                   a.status AS assignment_status,
                   c.course_id, c.is_archived, cc.code AS course_code,
                   cc.title AS course_title, e.status AS enrollment_status,
                   s.submission_id, s.status AS submission_status,
                   s.submitted_at, s.final_score,
                   (SELECT COUNT(*) FROM assignment_question aq
                     WHERE aq.assign_id = a.assign_id) AS question_count
            FROM enrollment e
            JOIN course c          ON c.course_id = e.course_id
            JOIN course_catalog cc ON cc.code = c.code
            JOIN assignment a      ON a.course_id = c.course_id
            LEFT JOIN submission s ON s.enrollment_id = e.enrollment_id
                                  AND s.assign_id = a.assign_id
            WHERE e.student_id = %s
            """,
            (per_id,),
        )
        rows = dict_rows(cur)
    finally:
        conn.close()

    now = now_str()
    items, courses = [], {}
    for r in rows:
        if (str(r["assignment_status"]).lower() == "draft"
                or str(r["enrollment_status"]).lower() in INACTIVE_ENROLLMENT_STATUSES):
            continue
        courses[r["course_id"]] = r["course_code"]
        if course_filter and r["course_id"] != course_filter:
            continue

        overdue = now > r["due_at"]
        if r["submission_status"] == "Graded":
            status, css = "Graded", "graded"
        elif r["submitted_at"]:
            status, css = "Submitted", "submitted"
        elif overdue:
            status, css = "Overdue", "overdue"
        elif r["submission_id"]:
            status, css = "In progress", "progress"
        else:
            status, css = "Not started", "new"

        if status == "Graded":
            grade = f"{fmt_score(r['final_score'])}/{fmt_score(r['maximum_score'])}"
            action = "Review and practice"
        elif status == "Submitted":
            grade, action = None, ("Practice" if overdue else "View")
        elif status == "Overdue":
            grade, action = None, "Practice"
        elif status == "In progress":
            grade, action = None, "Continue"
        else:
            grade, action = None, "Start"

        items.append({
            "assign_id": r["assign_id"], "title": r["title"], "type": r["type"],
            "course_id": r["course_id"], "course_code": r["course_code"],
            "course_title": r["course_title"], "due_display": r["due_at"][:16],
            "due_at": r["due_at"], "questions": r["question_count"],
            "max_score": fmt_score(r["maximum_score"]),
            "status": status, "css": css, "grade": grade, "action": action,
            "todo": status in ("Not started", "In progress"),
        })

    todo = sorted((i for i in items if i["todo"]), key=lambda i: i["due_at"])
    rest = sorted((i for i in items if not i["todo"]), key=lambda i: i["due_at"], reverse=True)
    items = todo + rest

    summary = {
        "total": len(items),
        "todo": len(todo),
        "submitted": sum(1 for i in items if i["status"] == "Submitted"),
        "graded": sum(1 for i in items if i["status"] == "Graded"),
    }
    return render_template(
        "student/assignments.html", items=items, summary=summary,
        courses=sorted(courses.items(), key=lambda kv: kv[1]),
        course_filter=course_filter,
    )


# --------------------------------------------------------------------------
# Exercise page (view + all POST actions)
# --------------------------------------------------------------------------

@submissions_bp.route("/student/assignments/<int:assign_id>", methods=["GET", "POST"])
@login_required("student")
def exercise(assign_id):
    per_id = session["per_id"]
    conn = get_connection()
    try:
        cur = conn.cursor()
        assignment = load_assignment(cur, per_id, assign_id)

        if request.method == "POST":
            anchor = handle_post(cur, assignment)
            conn.commit()
            target = url_for("submissions.exercise", assign_id=assign_id)
            return redirect(f"{target}#q{anchor}" if anchor else target)

        submission = get_submission(cur, assignment["enrollment_id"], assign_id)
        context = build_exercise_context(cur, assignment, submission)
        return render_template("student/exercise.html", **context)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def handle_post(cur, assignment):
    """Run one form action. Returns the question id to scroll back to (or None)."""
    assign_id = assignment["assign_id"]
    action = request.form.get("action", "")
    kind, _, arg = action.partition(":")
    if kind == "noop":
        return None
    if assignment["is_archived"]:
        flash("This course is archived: the assignment is read-only.", "error")
        return None

    submission = get_submission(cur, assignment["enrollment_id"], assign_id)
    mode = get_mode(assignment, submission)
    questions = load_questions(cur, assign_id)
    by_id = {q["question_id"]: q for q in questions}
    spent = time_spent_from(request.form.get("opened_at"))

    qid = None
    if kind in ("check", "hint"):
        try:
            qid = int(arg)
        except ValueError:
            abort(400)
        if qid not in by_id:
            abort(404)

    # ---- graded draft: save / submit -------------------------------------
    if kind in ("save", "submit"):
        if mode != "open":
            flash("Graded answers are locked for this assignment.", "error")
            return None
        answers, errors = parse_answers(questions, request.form)
        for message in errors:
            flash(message, "error")
        if answers:
            submission = get_or_create_submission(cur, assignment)
            saved = 0
            for question_id, answer in answers.items():
                _, created = store_attempt(cur, submission["submission_id"],
                                           by_id[question_id], answer, spent)
                saved += 1 if created else 0
            if kind == "save":
                flash(f"Progress saved ({saved} new answer(s))." if saved
                      else "Nothing new to save.", "success" if saved else "info")
        elif kind == "save" and not errors:
            flash("Nothing to save yet.", "info")

        if kind == "submit":
            submit_assignment(cur, assignment, submission, questions, errors)
        return None

    # ---- practice: check one question -------------------------------------
    if kind == "check":
        if mode != "practice":
            flash("Practice opens after the deadline or once your grade is released.", "error")
            return qid
        answers, errors = parse_answers(questions, request.form, only_qid=qid)
        for message in errors:
            flash(message, "error")
        if qid in answers:
            submission = get_or_create_submission(cur, assignment)
            attempt, created = store_attempt(cur, submission["submission_id"],
                                             by_id[qid], answers[qid], spent)
            if attempt["is_correct"] == 1:
                flash("Correct!", "success")
            elif attempt["is_correct"] == 0:
                flash("Not quite. Try again or request a hint.", "warning")
            else:
                flash("Answer saved. Essays are reviewed by your teacher.", "info")
        return qid

    # ---- hint request (graded draft or practice) --------------------------
    if kind == "hint":
        if mode == "locked":
            flash("Hints are available again after the deadline.", "error")
            return qid
        if mode == "open":  # keep what the student typed before asking
            answers, errors = parse_answers(questions, request.form)
            if answers:
                submission = get_or_create_submission(cur, assignment)
                for question_id, answer in answers.items():
                    store_attempt(cur, submission["submission_id"], by_id[question_id],
                                  answer, spent)
        submission = get_or_create_submission(cur, assignment)
        hint = next_hint(cur, submission["submission_id"], qid)
        if hint is None:
            flash("No more hints are available for this question.", "info")
            return qid
        request_id = next_id(cur, "hint_request")
        cur.execute(
            """
            INSERT INTO hint_request (request_id, submission_id, hint_id, requested_at)
            VALUES (%s, %s, %s, %s)
            """,
            (request_id, submission["submission_id"], hint["hint_id"], now_str()),
        )
        last = latest_attempt(cur, submission["submission_id"], qid)
        if last is not None:  # the hint helps with the attempt the student just made
            cur.execute(
                "INSERT INTO hint_request_attempt (request_id, attempt_id) VALUES (%s, %s)",
                (request_id, last["attempt_id"]),
            )
        flash(f"Hint {hint['hint_level']} unlocked.", "success")
        return qid

    abort(400)


def submit_assignment(cur, assignment, submission, questions, errors):
    """Hand the assignment in. Only valid in 'open' mode; never sets a grade."""
    if errors:
        flash("Fix the errors above, then submit again.", "error")
        return
    if submission is None:
        flash("Answer at least one question before submitting.", "error")
        return

    sid = submission["submission_id"]
    answered, problems = 0, []
    for q in questions:
        last = latest_attempt(cur, sid, q["question_id"])
        if last is None:
            continue
        answered += 1
        if q["qtype"] == "essay" and q["min_words"] \
                and count_words(last["answer_text"]) < q["min_words"]:
            problems.append(f"Question {q['position']}: the essay needs at least "
                            f"{q['min_words']} words.")
    if answered == 0:
        flash("Answer at least one question before submitting.", "error")
        return
    if problems:
        for message in problems:
            flash(message, "error")
        return

    cur.execute(
        """
        UPDATE submission
        SET submitted_at = %s, status = 'Submitted'
        WHERE submission_id = %s AND submitted_at IS NULL
        """,
        (now_str(), sid),
    )
    missing = len(questions) - answered
    if missing:
        flash(f"Assignment submitted. {missing} question(s) were left unanswered.", "warning")
    else:
        flash("Assignment submitted. Your teacher will release the grade.", "success")


def build_exercise_context(cur, assignment, submission):
    mode = get_mode(assignment, submission)
    show_feedback = mode == "practice"
    reveal = bool(submission and submission["status"] == "Graded")
    questions = load_questions(cur, assignment["assign_id"])
    ids = [q["question_id"] for q in questions]

    latest, counts, selected, used, totals, model = {}, {}, {}, {}, {}, {}
    if submission:
        cur.execute(
            """
            SELECT attempt_id, question_id, attempt_number, answer_text,
                   is_correct, attempted_at
            FROM attempt WHERE submission_id = %s
            ORDER BY question_id, attempt_number
            """,
            (submission["submission_id"],),
        )
        for a in dict_rows(cur):
            latest[a["question_id"]] = a
            counts[a["question_id"]] = counts.get(a["question_id"], 0) + 1
        attempt_ids = [a["attempt_id"] for a in latest.values()]
        if attempt_ids:
            cur.execute(
                f"SELECT attempt_id, option_id FROM attempt_selected_option "
                f"WHERE attempt_id IN ({in_clause(attempt_ids)})", attempt_ids)
            for attempt_id, option_id in cur.fetchall():
                selected.setdefault(attempt_id, set()).add(option_id)
        cur.execute(
            """
            SELECT h.question_id, h.hint_id, h.hint_level, h.content
            FROM hint_request hr JOIN hint h ON h.hint_id = hr.hint_id
            WHERE hr.submission_id = %s
            ORDER BY h.question_id, h.hint_level, hr.requested_at
            """,
            (submission["submission_id"],),
        )
        for h in dict_rows(cur):
            used.setdefault(h["question_id"], {})[h["hint_id"]] = h
    if ids:
        cur.execute(
            f"SELECT question_id, COUNT(*) FROM hint "
            f"WHERE question_id IN ({in_clause(ids)}) GROUP BY question_id", ids)
        totals = {qid: n for qid, n in cur.fetchall()}
        if reveal:
            cur.execute(
                f"SELECT question_id, model_answer FROM short_answer_question "
                f"WHERE question_id IN ({in_clause(ids)})", ids)
            model = {qid: text for qid, text in cur.fetchall()}

    items = []
    for q in questions:
        qid = q["question_id"]
        last = latest.get(qid)
        chosen = selected.get(last["attempt_id"], set()) if last else set()
        feedback = None
        if show_feedback and last:
            feedback = ("correct" if last["is_correct"] == 1
                        else "incorrect" if last["is_correct"] == 0 else "review")
        hints = list(used.get(qid, {}).values())
        items.append({
            "id": qid, "position": q["position"], "text": q["question_text"],
            "type": q["qtype"], "difficulty": q["difficulty"],
            "points": fmt_score(q["points"]),
            "multiple": bool(q["allows_multiple_answers"]),
            "min_words": q["min_words"], "max_words": q["max_words"],
            "options": [{
                "id": o["option_id"], "label": o["option_label"], "text": o["option_text"],
                "selected": o["option_id"] in chosen,
                # correctness leaves the server only once the grade is released
                "correct": (o["is_correct"] == 1) if reveal else None,
            } for o in q["options"]],
            "answer_text": (last["answer_text"] or "") if last else "",
            "attempts": counts.get(qid, 0),
            "feedback": feedback,
            "solution": model.get(qid) if reveal and q["qtype"] == "short" else None,
            "hints": hints,
            "hints_left": max(0, totals.get(qid, 0) - len(hints)),
        })

    due_passed = past_due(assignment)
    return {
        "assignment": {
            "id": assignment["assign_id"], "title": assignment["title"],
            "description": assignment["description"], "type": assignment["type"],
            "due_display": assignment["due_at"][:16],
            "max_score": fmt_score(assignment["maximum_score"]),
            "course_code": assignment["course_code"],
            "course_title": assignment["course_title"],
            "archived": bool(assignment["is_archived"]),
        },
        "mode": mode,
        "due_passed": due_passed,
        "submitted_at": submission["submitted_at"][:16] if submission and submission["submitted_at"] else None,
        "grade": (f"{fmt_score(submission['final_score'])}/{fmt_score(assignment['maximum_score'])}"
                  if reveal and submission["final_score"] is not None else None),
        "questions": items,
        "opened_at": time.time(),
    }
