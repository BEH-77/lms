import re
import secrets
from datetime import date
from functools import wraps

import bcrypt
import psycopg
from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for
from psycopg.rows import dict_row

from db import begin_write, connect_db, next_id

auth_bp = Blueprint("auth", __name__)
PROFILE_FIELDS = """
 l.login_id,l.username,l.email,p.per_id,p.per_fname,p.per_lname,
        s.student_number,s.std_major,t.department,t.tch_speciality,
        CASE WHEN s.per_id IS NOT NULL THEN 'student' ELSE 'teacher' END AS role
"""
PROFILE_FROM = """
 FROM login l JOIN person p USING(login_id)
 LEFT JOIN student s USING(per_id) LEFT JOIN teacher t USING(per_id)
 WHERE lower(l.is_active::text) IN ('1','true','t') AND ((s.per_id IS NULL) <> (t.per_id IS NULL))
"""


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def protect_forms():
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        supplied = request.form.get("csrf_token", "")
        if not session.get("csrf") or not secrets.compare_digest(
                supplied.encode(), session["csrf"].encode()):
            abort(400, "This form expired. Reload the page and try again.")


def current_user():
    if "user" not in g:
        g.user = None
        if "login_id" in session:
            with connect_db() as conn, conn.cursor(row_factory=dict_row) as cur:
                cur.execute("SELECT " + PROFILE_FIELDS + PROFILE_FROM + " AND l.login_id=%s", (session["login_id"],))
                g.user = cur.fetchone()
            if g.user is None:
                session.clear()
            else:
                session.update(per_id=g.user["per_id"], role=g.user["role"])
    return g.user


def require_role(role=None):
    def decorator(view):
        @wraps(view)
        def checked(*args, **kwargs):
            user = current_user()
            if user is None:
                return redirect(url_for("auth.login"))
            if role and user["role"] != role:
                abort(403)
            return view(*args, **kwargs)
        return checked
    return decorator


login_required = require_role


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "").encode()
        username, _, domain = email.partition("@")
        row = None
        if domain == "aui.ma" and username and 0 < len(password) <= 72:
            with connect_db() as conn, conn.cursor(row_factory=dict_row) as cur:
                cur.execute("SELECT " + PROFILE_FIELDS + ", l.password_hash" + PROFILE_FROM +
                            " AND l.username=%s", (username,))
                row = cur.fetchone()
                if row:
                    stored = row["password_hash"]
                    try:
                        valid = bcrypt.checkpw(password, stored.encode())
                    except ValueError:
                        valid = False
                    if valid:
                        session.clear()
                        session.update(login_id=row["login_id"], per_id=row["per_id"], role=row["role"])
                        return redirect(url_for("home"))
        flash("The identifier or password is incorrect, or the account is inactive.", "error")
    return render_template("login.html")


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        data = {k: request.form.get(k, "").strip() for k in
                ("email", "first", "last", "origin", "birth", "phone", "number", "major")}
        email = data["email"].lower()
        password = request.form.get("password", "").encode()
        try:
            birth = date.fromisoformat(data["birth"])
            if birth > date.today():
                raise ValueError
            if not (re.fullmatch(r"[a-z0-9._-]{1,150}@aui\.ma", email)
                    and 8 <= len(password) <= 72 and data["origin"] in
                    ("Moroccan", "Other African", "International")
                    and re.fullmatch(r"\+?[0-9]{8,12}", data["phone"])
                    and all(0 < len(data[k]) <= 100 for k in ("first", "last"))
                    and 0 < len(data["number"]) <= 12 and len(data["major"]) <= 100):
                raise ValueError
            hashed = bcrypt.hashpw(password, bcrypt.gensalt()).decode()
            with connect_db() as conn, conn.cursor() as cur:
                begin_write(cur)
                account = next_id(cur, "login")
                person = next_id(cur, "person")
                cur.execute("""INSERT INTO login(login_id,email,username,password_hash,is_active)
                               VALUES(%s,%s,%s,%s,'1')""",
                            (account, email, email.split("@")[0], hashed))
                cur.execute("""INSERT INTO person(per_id,login_id,per_fname,per_lname,name_origin,
                               date_of_birth,phone) VALUES(%s,%s,%s,%s,%s,%s,%s)""",
                            (person, account, data["first"], data["last"], data["origin"],
                             birth.isoformat(), data["phone"]))
                cur.execute("INSERT INTO student(per_id,student_number,std_major) VALUES(%s,%s,%s)",
                            (person, data["number"], data["major"] or None))
        except (ValueError, psycopg.DataError, psycopg.IntegrityError):
            flash("Check your details. The identifier, student number and phone must be unique.", "error")
        else:
            flash("Account created. Sign in to continue.")
            return redirect(url_for("auth.login"))
    return render_template("register.html")


@auth_bp.get("/profile")
@require_role()
def profile():
    return render_template("profile.html", user=current_user())


@auth_bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("auth.login"))
