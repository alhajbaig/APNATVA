"""APNATVA (अपनात्व) — Slim Modular Flask Entry Point."""

from __future__ import annotations

from typing import Any

from flask import Flask, jsonify, render_template, request, session
from werkzeug.exceptions import HTTPException

from config import Config
from database.db import init_app, init_db
from routes import register_blueprints
from services.auth_helpers import derive_friendly_name, short_name
from services.scheduler import start_scheduler


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    """Create and configure the modular APNATVA Flask application."""
    app = Flask(__name__)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    init_db(app.config["DATABASE_PATH"])
    init_app(app)
    register_blueprints(app)
    from routes.caregiver_voice import caregiver_voice_bp  # additive isolated caregiver voice blueprint
    from routes.health_report import health_report_bp  # additive clinical PDF report blueprint
    from routes.pill_refill import pill_refill_bp  # additive smart pill refill blueprint
    from routes.prescription_ocr import prescription_ocr_bp  # additive prescription OCR blueprint
    from routes.wake_alert import wake_alert_bp  # additive Hey Saathi no-response safety alert
    from routes.mood_detection import mood_detection_bp  # additive live voice mood & stress detection
    from routes.watch_vitals import watch_vitals_bp  # additive isolated smartwatch vitals blueprint
    app.register_blueprint(caregiver_voice_bp)
    app.register_blueprint(health_report_bp)
    app.register_blueprint(pill_refill_bp)
    app.register_blueprint(prescription_ocr_bp)
    app.register_blueprint(wake_alert_bp)
    app.register_blueprint(mood_detection_bp)
    app.register_blueprint(watch_vitals_bp)

    @app.context_processor
    def inject_user_context() -> dict[str, Any]:
        full_name = session.get("name", "")
        lang = session.get("language_pref", "hinglish")
        return {
            "current_user": {
                "is_authenticated": "user_id" in session,
                "user_id": session.get("user_id"),
                "role": session.get("role"),
                "name": full_name,
                "short_name": short_name(full_name) if full_name else "",
                "friendly_name": derive_friendly_name(full_name, lang) if full_name else "",
                "email": session.get("email"),
                "login_code": session.get("login_code"),
                "language_pref": lang,
            }
        }

    @app.errorhandler(HTTPException)
    def handle_http_exception(exc: HTTPException):
        code = exc.code or 500
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": exc.description, "status_code": code}), code
        if code == 404:
            return render_template("errors/404.html"), 404
        if code >= 500:
            return render_template("errors/500.html"), code
        return exc

    @app.errorhandler(Exception)
    def handle_unexpected_exception(exc: Exception):
        if request.path.startswith("/api/"):
            return (
                jsonify({"ok": False, "error": "An unexpected server error occurred."}),
                500,
            )
        if not app.debug:
            return render_template("errors/500.html"), 500
        raise exc

    start_scheduler(app)
    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=app.config.get("PORT", 5000), debug=app.config.get("DEBUG", True))
