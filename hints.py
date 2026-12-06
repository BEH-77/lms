from datetime import datetime, timezone

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from psycopg.rows import dict_row

from ai import follow_up, generate_hint
from auth import current_user, require_role
from db import begin_write, connect_db, next_id

hints_bp = Blueprint("hints", __name__)


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(" ", timespec="microseconds")


def owned_question(cur, teacher, question):
    cur.execute("SELECT question_text FROM question WHERE question_id=%s AND author_teacher_id=%s",
                (question, teacher))
    row = cur.fetchone()
    if not row:
        abort(404)
    return row["question_text"]


def load_session(cur, teacher, sid):
    cur.execute("""SELECT s.session_id,s.question_id,s.status,q.question_text
                   FROM hint_authoring_session s JOIN question q USING(question_id)
                   WHERE s.session_id=%s AND s.teacher_id=%s AND q.author_teacher_id=%s""",
                (sid, teacher, teacher))
    selected = cur.fetchone()
    if not selected:
        abort(404)
    cur.execute("""SELECT turn_number,speaker,message FROM hint_authoring_log
                   WHERE session_id=%s ORDER BY turn_number""", (sid,))
    return selected, cur.fetchall()


def append_turn(cur, sid, turn, speaker, message):
    cur.execute("""INSERT INTO hint_authoring_log(log_id,session_id,turn_number,speaker,message,logged_at)
                   VALUES(%s,%s,%s,%s,%s,%s)""",
                (next_id(cur, "hint_authoring_log"), sid, turn, speaker, message, now()))


@hints_bp.get("/teacher/hints")
@require_role("teacher")
def studio():
    teacher = current_user()["per_id"]
    sid = request.args.get("session_id", type=int)
    question = request.args.get("question_id", type=int)
    with connect_db() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT question_id,question_text FROM question WHERE author_teacher_id=%s ORDER BY question_id",
                    (teacher,))
        questions = cur.fetchall()
        selected, turns = load_session(cur, teacher, sid) if sid else (None, [])
        if selected:
            question = selected["question_id"]
        elif questions and question is None:
            question = questions[0]["question_id"]
        if question is not None:
            owned_question(cur, teacher, question)
        cur.execute("""SELECT session_id,status FROM hint_authoring_session
                       WHERE teacher_id=%s AND question_id=%s ORDER BY session_id DESC""", (teacher, question))
        sessions = cur.fetchall()
        cur.execute("""SELECT hint_id,hint_level,content,source FROM hint
                       WHERE question_id=%s ORDER BY hint_level,hint_id DESC""", (question,))
        approved = cur.fetchall()
        cur.execute("""SELECT h.hint_level,f.rating,f.comment FROM hint_feedback f JOIN hint h USING(hint_id)
                       WHERE h.question_id=%s AND f.teacher_id=%s ORDER BY f.feedback_id DESC LIMIT 10""",
                    (question, teacher))
        feedback = cur.fetchall()
    return render_template("teacher/hints.html", questions=questions, question=question,
                           selected=selected, turns=turns, sessions=sessions, approved=approved, feedback=feedback)


@hints_bp.post("/teacher/hints")
@require_role("teacher")
def change():
    form = request.form
    teacher = current_user()["per_id"]
    action = form.get("action")
    sid = form.get("session_id", type=int)
    question = form.get("question_id", type=int)
    message = form.get("content", "").strip()
    revision = form.get("turn", type=int)
    if action in {"draft", "discuss", "manual", "approve"} and not 0 < len(message) <= 2000:
        abort(400, "Enter between 1 and 2,000 characters.")
    draft = None
    if action in {"draft", "discuss"}:
        # Never hold a transaction or lock while waiting for a provider.
        with connect_db() as conn, conn.cursor(row_factory=dict_row) as cur:
            selected, turns = load_session(cur, teacher, sid)
            if selected["status"] == "Completed" or revision != (turns[-1]["turn_number"] if turns else 0):
                abort(409, "Reload this session before drafting.")
        generate = follow_up if action == "discuss" else generate_hint
        draft = generate(selected["question_text"], message, turns)
    with connect_db() as conn, conn.cursor(row_factory=dict_row) as cur:
        begin_write(cur)
        if action == "start":
            owned_question(cur, teacher, question)
            sid = next_id(cur, "hint_authoring_session")
            cur.execute("""INSERT INTO hint_authoring_session(session_id,teacher_id,question_id,started_at,status)
                           VALUES(%s,%s,%s,%s,'In progress')""", (sid, teacher, question, now()))
        elif action == "rate":
            owned_question(cur, teacher, question)
            hint = form.get("hint_id", type=int)
            rating = form.get("rating", type=int)
            if rating not in range(1, 6) or len(message) > 1000:
                abort(400)
            cur.execute("""INSERT INTO hint_feedback(feedback_id,hint_id,teacher_id,rating,comment,created_at)
                           SELECT %s,hint_id,%s,%s,%s,%s FROM hint WHERE hint_id=%s AND question_id=%s""",
                        (next_id(cur, "hint_feedback"), teacher, rating, message or None, now(), hint, question))
            if not cur.rowcount:
                abort(404)
        elif action in {"draft", "discuss", "manual", "approve"}:
            selected, turns = load_session(cur, teacher, sid)
            question = selected["question_id"]
            last = turns[-1]["turn_number"] if turns else 0
            if selected["status"] == "Completed" or last != revision:
                abort(409, "This session changed. Reload before saving.")
            if action == "approve":
                level = form.get("level", type=int)
                if selected["status"] != "Draft ready" or level not in (1, 2, 3) or not turns:
                    abort(400)
                source = "AI-assisted session" if turns[-1]["speaker"] == "AI assistant" else "Manual"
                hint = next_id(cur, "hint")
                cur.execute("""INSERT INTO hint(hint_id,question_id,hint_level,content,source)
                               VALUES(%s,%s,%s,%s,%s)""", (hint, question, level, message, source))
                cur.execute("INSERT INTO hint_session_output(session_id,hint_id) VALUES(%s,%s)", (sid, hint))
                status = "Completed"
            else:
                append_turn(cur, sid, last + 1, "teacher", message)
                if draft:
                    append_turn(cur, sid, last + 2, "AI assistant", draft)
                status = "Draft ready" if (draft and action == "draft") or action == "manual" else "In progress"
                if action != "manual" and not draft:
                    flash("AI is unavailable. Your guidance was saved. You can write a manual draft.")
            cur.execute("UPDATE hint_authoring_session SET status=%s WHERE session_id=%s", (status, sid))
        else:
            abort(400)
    return redirect(url_for("hints.studio", question_id=question, session_id=sid))
