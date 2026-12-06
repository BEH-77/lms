import os
from importlib import import_module

import psycopg
from flask import Blueprint, Flask, redirect, render_template, request, url_for
from werkzeug.exceptions import HTTPException

from auth import auth_bp, csrf_token, current_user, protect_forms
from hints import hints_bp


def create_app():
    app = Flask(__name__)
    secret = os.environ.get("FLASK_SECRET_KEY")
    if not secret:
        raise RuntimeError("Set FLASK_SECRET_KEY before starting Schola.")
    app.config.update(SECRET_KEY=secret, SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SAMESITE="Lax", MAX_CONTENT_LENGTH=128 * 1024,
                      SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE") == "1")
    app.register_blueprint(auth_bp)
    app.register_blueprint(hints_bp)
    for name in ("courses", "assignments", "submissions", "analytics"):
        # Empty teammate modules have no blueprint yet.
        module = import_module(name)
        for blueprint in vars(module).values():
            if isinstance(blueprint, Blueprint) and blueprint.name not in app.blueprints:
                app.register_blueprint(blueprint)
    app.before_request(protect_forms)
    app.jinja_env.globals.update(csrf_token=csrf_token, current_user=current_user)
    paths = {rule.rule for rule in app.url_map.iter_rules() if "GET" in rule.methods}
    app.jinja_env.globals["available_paths"] = paths

    @app.get("/")
    def home():
        user = current_user()
        if user is None:
            return redirect(url_for("auth.login"))
        dashboard = "/" + user["role"]
        return redirect(dashboard if dashboard in paths else url_for("auth.profile"))

    @app.errorhandler(HTTPException)
    def http_error(error):
        return render_template("base.html", error_text=error.description, error_code=error.code), error.code

    @app.errorhandler(psycopg.Error)
    def db_error(error):
        app.logger.warning("PostgreSQL failure on %s (%s)", request.endpoint, type(error).__name__)
        return "The database could not complete this request. Please try again.", 503

    return app


if __name__ == "__main__":
    create_app().run()
