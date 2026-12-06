"""
Minimal stand-in app so you can run and demo the courses feature on its own.

The real app (auth, assignments, hints...) comes from the other branches; once
merged, you only need `app.register_blueprint(courses_bp)` there and can ignore
this file.  The password-less "dev login" is ONLY switched on when you set
SCHOLA_DEV_LOGIN=1 - never enable it on a shared server.

    export DATABASE_URL="postgresql://USER:PASS@localhost/lms"
    export SCHOLA_DEV_LOGIN=1
    flask --app app run --port 3000
"""
import os

from flask import Flask, abort, redirect, render_template_string, session, url_for

from courses import courses_bp, get_db


def create_app(config=None):
    app = Flask(__name__)
    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-only-change-me")
    app.config.update(config or {})
    app.register_blueprint(courses_bp)

    @app.route("/")
    def index():
        if session.get("per_id"):
            return redirect(url_for("courses.home"))
        if not app.config.get("DEV_LOGIN") and os.environ.get("SCHOLA_DEV_LOGIN") != "1":
            return "Sign in through the Schola login page.", 401
        with get_db().cursor() as cur:
            cur.execute("""SELECT 'teacher' AS role, p.per_fname, p.per_lname, l.email
                             FROM teacher t JOIN person p ON p.per_id = t.per_id
                             JOIN login l ON l.login_id = p.login_id ORDER BY t.per_id LIMIT 5""")
            teachers = cur.fetchall()
            cur.execute("""SELECT 'student' AS role, p.per_fname, p.per_lname, l.email
                             FROM student s JOIN person p ON p.per_id = s.per_id
                             JOIN login l ON l.login_id = p.login_id ORDER BY s.per_id LIMIT 5""")
            students = cur.fetchall()
        return render_template_string("""
          {% extends "base.html" %}{% block content %}
          <h1>Development sign-in</h1><p class="sub">Stand-in for the real login. Pick someone to explore as.</p>
          <div class="card"><ul class="clean">{% for u in people %}
            <li><a href="{{ url_for('dev_login', email=u.email) }}">{{ u.per_fname }} {{ u.per_lname }}</a>
            <span class="pill">{{ u.role }}</span> <span class="small muted">{{ u.email }}</span></li>
          {% endfor %}</ul></div>{% endblock %}""", people=teachers + students)

    @app.route("/dev-login/<email>")
    def dev_login(email):
        if not app.config.get("DEV_LOGIN") and os.environ.get("SCHOLA_DEV_LOGIN") != "1":
            abort(404)
        with get_db().cursor() as cur:
            cur.execute("""SELECT p.per_id, (t.per_id IS NOT NULL) AS is_teacher
                             FROM login l JOIN person p ON p.login_id = l.login_id
                             LEFT JOIN teacher t ON t.per_id = p.per_id
                            WHERE l.email = %s AND l.is_active = 1""", (email,))
            row = cur.fetchone()
        if row is None:
            abort(404)
        session.clear()
        session["per_id"] = row["per_id"]
        session["role"] = "teacher" if row["is_teacher"] else "student"
        return redirect(url_for("courses.home"))

    @app.route("/logout")
    def logout():
        session.clear()
        return redirect("/")

    return app


app = create_app()
