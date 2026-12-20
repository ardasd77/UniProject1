"""Фабрика Flask-приложения «Склад»."""
import os

from datetime import datetime

from flask import Flask, render_template
from flask_wtf.csrf import CSRFError, CSRFProtect

from . import db, demo, services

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

    app.cli.add_command(demo.load_demo_command)

    from .routes import bp
    app.register_blueprint(bp)

    # БД, созданная до появления новых колонок, обновляется при запуске
    if os.path.exists(app.config["DATABASE"]):
        conn = db.connect(app.config["DATABASE"])
        try:
            db.upgrade_db(conn)
        finally:
            conn.close()

    register_template_helpers(app)
    register_error_pages(app)

    return app


def msk(value):
    """Время события из БД (UTC) → строка по Москве «ДД.ММ.ГГГГ ЧЧ:ММ МСК»."""
    if not value:
        return ""
    moment = datetime.fromisoformat(value).astimezone(services.MOSCOW)
    return moment.strftime("%d.%m.%Y %H:%M") + " МСК"


def register_template_helpers(app):
    app.add_template_filter(msk, "msk")
    app.jinja_env.globals.update(
        DOC_TYPES=services.DOC_TYPES,
        STATUSES=services.STATUSES,
    )


def register_error_pages(app):
    @app.errorhandler(CSRFError)
    def csrf_error(e):
        return render_template(
            "error.html", title="Форма устарела",
            message="Страница была открыта слишком давно или форма отправлена не "
                    "с этого сайта. Обновите страницу и повторите действие.",
        ), 400

    @app.errorhandler(404)
    def not_found(e):
        return render_template("error.html", title="Не найдено",
                               message="Такой страницы или записи нет."), 404
