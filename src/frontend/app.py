"""Flask app of the input front end (TASKS T16). Local only: it binds 127.0.0.1 and every POST carries the
session token of this run (a page of another site cannot post to it)."""
from __future__ import annotations

import re
import secrets
from typing import Any

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, send_file, url_for

from src.frontend import model as m
from src.frontend.runner import STEPS, Runner

ROW_FIELD = re.compile(r"^r:(?P<key>[^:]+):(?P<row>\d+):(?P<col>\d+)$")


def create_app(runner: Runner | None = None) -> Flask:
    app = Flask(__name__)
    app.config["SECRET_KEY"] = secrets.token_hex(16)
    app.config["TOKEN"] = secrets.token_urlsafe(24)
    app.config["MAX_CONTENT_LENGTH"] = 40 * 1024 * 1024
    app.extensions["runner"] = runner or Runner()

    @app.context_processor
    def _globals() -> dict[str, Any]:
        return {"token": app.config["TOKEN"], "sheets": m.workbook_sheets(), "readonly": m.is_readonly}

    @app.before_request
    def _check_token() -> None:
        if request.method == "POST":
            sent = request.form.get("_token") or request.headers.get("X-Token")
            if not sent or not secrets.compare_digest(sent, app.config["TOKEN"]):
                abort(403, "missing or wrong form token: reload the page")

    def project(name: str) -> m.Project:
        try:
            return m.Project(name)
        except m.FrontendError as exc:
            abort(404, str(exc))

    @app.errorhandler(m.FrontendError)
    def _frontend_error(exc: m.FrontendError):
        flash(str(exc), "error")
        return redirect(request.referrer or url_for("home"))

    # ------------------------------------------------------------------------------------ projects
    @app.get("/")
    def home():
        return render_template("home.html", projects=m.project_names())

    @app.post("/new")
    def new_project():
        p = m.create_project(request.form.get("name", ""))
        flash(f"Project {p.name} created. Fill in the settings first.", "ok")
        return redirect(url_for("settings", name=p.name))

    @app.get("/p/<name>")
    def overview(name: str):
        p = project(name)
        return render_template("overview.html", p=p, st=m.status(p), job=app.extensions["runner"].job)

    @app.route("/p/<name>/settings", methods=["GET", "POST"])
    def settings(name: str):
        p = project(name)
        values = m.read_settings(p)
        if request.method == "POST":
            p.guard()
            values, errors = m.parse_settings(request.form)
            if errors:
                for e in errors:
                    flash(e, "error")
                return render_template("settings.html", p=p, values=values, specs=m.SETTINGS, problem=None)
            problem = m.write_settings(p, values)
            flash("Settings saved." + (" Still needed: " + problem if problem else ""), "warn" if problem else "ok")
            return redirect(url_for("settings", name=name))
        return render_template("settings.html", p=p, values=values, specs=m.SETTINGS, problem=m.settings_problem(p))

    # ------------------------------------------------------------------------------------ workbook
    @app.route("/p/<name>/inputs/<int:sheet>", methods=["GET", "POST"])
    def inputs(name: str, sheet: int):
        p = project(name)
        sheets = m.workbook_sheets()
        if not 0 <= sheet < len(sheets):
            abort(404)
        sh = sheets[sheet]
        errors: list[dict[str, str]] = []
        posted: dict[str, Any] | None = None
        if request.method == "POST":
            fields, rows = form_values(request.form, sh)
            errors = m.save_inputs(p, fields, rows)
            if not errors:
                flash(f"{sh['name']}: saved.", "ok")
                return redirect(url_for("inputs", name=name, sheet=sheet))
            flash(f"{sh['name']}: nothing saved, {len(errors)} entr{'y is' if len(errors) == 1 else 'ies are'} invalid.",
                  "error")
            posted = {"fields": fields, "rows": rows}
        state = m.workbook_state(p)
        if posted:      # show what the user typed, with the errors
            state["fields"].update(posted["fields"])
            state["rows"].update(posted["rows"])
        extra: dict[str, Any] = {}
        if sh["is_table"] and sh["rows"]["key"] == "foundation.property_line_columns":
            extra["columns"], extra["columns_reason"] = m.base_columns(p)
        return render_template("inputs.html", p=p, sh=sh, state=state, errors=errors,
                               labels=m.model_labels(p), **extra)

    # ------------------------------------------------------------------------------------ images
    @app.get("/p/<name>/images")
    def images(name: str):
        p = project(name)
        slots = []
        for s in m.image_slots():
            try:
                f, err = m.image_file(p, s["key"]), None
            except Exception as exc:  # an unreadable file is shown, not hidden
                f, err = None, str(exc)
            slots.append({**s, "file": f.name if f else None, "error": err})
        return render_template("images.html", p=p, slots=slots)

    @app.post("/p/<name>/images/<key>")
    def image_upload(name: str, key: str):
        p = project(name)
        if request.form.get("delete"):
            m.delete_image(p, key)
            flash(f"{key}: image removed.", "ok")
        else:
            up = request.files.get("file")
            if up is None or not up.filename:
                raise m.FrontendError("choose a PNG or JPEG file first")
            m.save_image(p, key, up.read(), up.filename)
            flash(f"{key}: image saved.", "ok")
        return redirect(url_for("images", name=name) + f"#{key}")

    @app.get("/p/<name>/image/<key>")
    def image_view(name: str, key: str):
        f = m.image_file(project(name), key)
        if f is None:
            abort(404)
        return send_file(f)

    # ------------------------------------------------------------------------------------ run
    @app.get("/p/<name>/run")
    def run(name: str):
        p = project(name)
        return render_template("run.html", p=p, st=m.status(p), steps=STEPS, job=app.extensions["runner"].job)

    @app.post("/p/<name>/run/<step>")
    def run_step(name: str, step: str):
        p = project(name)
        if step not in STEPS:
            abort(404)
        if step.startswith("extract") and p.readonly:
            raise m.FrontendError("the committed sample is never re-extracted (D17)")
        try:
            app.extensions["runner"].start(step, p.name, force=bool(request.form.get("force")))
        except RuntimeError as exc:
            raise m.FrontendError(str(exc)) from None
        return redirect(url_for("run", name=name))

    @app.get("/job")
    def job():
        j = app.extensions["runner"].job
        return jsonify(j.as_dict() if j else None)

    @app.get("/p/<name>/out/<what>")
    def output(name: str, what: str):
        path = project(name).output(what)
        if not path.exists():
            abort(404, f"{what} not built yet")
        return send_file(path, mimetype="text/plain; charset=utf-8" if path.suffix == ".md" else None)

    return app


def form_values(form, sheet: dict[str, Any]) -> tuple[dict[str, Any], dict[str, list[list[Any]]]]:
    """Field values (f:<key>) and table rows (r:<key>:<row>:<col>) of one sheet's form."""
    fields: dict[str, Any] = {}
    rows: dict[str, list[list[Any]]] = {}
    if sheet["is_table"]:
        key, n = sheet["rows"]["key"], len(sheet["rows"]["columns"])
        cells: dict[int, list[Any]] = {}
        for name, value in form.items():
            hit = ROW_FIELD.match(name)
            if hit and hit["key"] == key and int(hit["col"]) < n:
                cells.setdefault(int(hit["row"]), [None] * n)[int(hit["col"])] = value.strip() or None
        rows[key] = [cells[i] for i in sorted(cells)]
    else:
        for f in sheet["fields"]:
            if f"f:{f['key']}" in form:
                value = form[f"f:{f['key']}"].strip()
                fields[f["key"]] = value or None
    return fields, rows
