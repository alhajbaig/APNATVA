"""Flask Blueprints package for APNATVA."""

from flask import Flask

from routes.auth import auth_bp
from routes.caregiver_api import caregiver_api_bp
from routes.emergency_api import emergency_api_bp
from routes.family_api import family_api_bp
from routes.medicines_api import medicines_api_bp
from routes.notifications_api import notifications_api_bp
from routes.pages import pages_bp
from routes.reminders_api import reminders_api_bp
from routes.saathi_api import saathi_api_bp
from routes.schedule_api import schedule_api_bp
from routes.talk_api import talk_api_bp


def register_blueprints(app: Flask) -> None:
    """Register all APNATVA route Blueprints on the Flask app."""
    app.register_blueprint(pages_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(medicines_api_bp)
    app.register_blueprint(schedule_api_bp)
    app.register_blueprint(talk_api_bp)
    app.register_blueprint(caregiver_api_bp)
    app.register_blueprint(emergency_api_bp)
    app.register_blueprint(family_api_bp)
    app.register_blueprint(notifications_api_bp)
    app.register_blueprint(reminders_api_bp)
    app.register_blueprint(saathi_api_bp)
