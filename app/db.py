"""Подключение к SQLite и инициализация схемы."""
import sqlite3
from pathlib import Path

import click
from flask import current_app, g

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def _lower(value):
    return value.lower() if isinstance(value, str) else value


def connect(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    # Встроенные lower()/LIKE в SQLite не знают кириллицу: «Болт» и «болт»
    # для них разные. Поиск товаров сравнивает строки через Python str.lower().
    conn.create_function("lower_ru", 1, _lower, deterministic=True)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(exc=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


# Колонки, добавленные после первой версии схемы. CREATE TABLE IF NOT EXISTS
# не меняет уже созданную таблицу, поэтому в старую БД их добавляет upgrade_db.
ADDED_COLUMNS = [
    ("products", "min_stock",
     "INTEGER NOT NULL DEFAULT 0 CHECK (min_stock >= 0)"),
]


def upgrade_db(conn):
    """Добавляет в существующую БД недостающие колонки. Данные не меняет."""
    for table, column, definition in ADDED_COLUMNS:
        columns = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        if columns and column not in columns:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    conn.commit()


def init_db():
    """Создаёт таблицы, если их нет, и обновляет старую схему. Данные не трогает."""
    conn = get_db()
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    upgrade_db(conn)


@click.command("init-db")
def init_db_command():
    init_db()
    click.echo(f"БД готова: {current_app.config['DATABASE']}")


def init_app(app):
    app.teardown_appcontext(close_db)
    app.cli.add_command(init_db_command)
