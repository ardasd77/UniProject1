"""Фабрика Flask-приложения «Склад»."""
import os

from flask import Flask
from flask_wtf.csrf import CSRFProtect

from . import db

csrf = CSRFProtect()


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    os.makedirs(app.instance_path, exist_ok=True)

    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-change-me"),
        DATABASE=os.environ.get(
            "DATABASE", os.path.join(app.instance_path, "warehouse.sqlite3")
        ),
        DISPLAY_TZ="Europe/Moscow",
    )
    if test_config:
        app.config.update(test_config)

    csrf.init_app(app)
    db.init_app(app)

    from .routes import bp
    app.register_blueprint(bp)

    return app
