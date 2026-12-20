import sqlite3

import pytest

from app.db import init_db


def add_product(db, sku="A-1", name="Товар"):
    return db.execute(
        "INSERT INTO products (sku, name) VALUES (?, ?)", (sku, name)
    ).lastrowid


def add_doc(db, number, doc_type, status="draft", date="2026-12-20"):
    return db.execute(
        "INSERT INTO documents (number, doc_date, doc_type, status) VALUES (?, ?, ?, ?)",
        (number, date, doc_type, status),
    ).lastrowid


def add_line(db, doc_id, product_id, qty):
    db.execute(
        "INSERT INTO document_lines (document_id, product_id, quantity) VALUES (?, ?, ?)",
        (doc_id, product_id, qty),
    )


def test_tables_exist(db):
    names = {r[0] for r in db.execute("SELECT name FROM sqlite_master")}
    assert {"products", "documents", "document_lines", "change_log", "stock_balances"} <= names


def test_init_db_is_idempotent(app, db):
    add_product(db)
    db.commit()
    init_db()
    assert db.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 1


def test_sku_unique(db):
    add_product(db)
    with pytest.raises(sqlite3.IntegrityError):
        add_product(db)


@pytest.mark.parametrize("qty", [0, -1, 1.5, "abc"])
def test_quantity_must_be_positive_integer(db, qty):
    p = add_product(db)
    d = add_doc(db, "П-1", "in")
    with pytest.raises(sqlite3.IntegrityError):
        add_line(db, d, p, qty)


@pytest.mark.parametrize("field,value", [
    ("doc_type", "move"), ("status", "deleted"), ("doc_date", "20.12.2026"), ("doc_date", "2026-02-30"),
])
def test_document_checks(db, field, value):
    row = {"number": "П-1", "doc_date": "2026-12-20", "doc_type": "in", "status": "draft"}
    row[field] = value
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO documents (number, doc_date, doc_type, status) VALUES (?, ?, ?, ?)",
            (row["number"], row["doc_date"], row["doc_type"], row["status"]),
        )


def test_line_requires_existing_product(db):
    d = add_doc(db, "П-1", "in")
    with pytest.raises(sqlite3.IntegrityError):
        add_line(db, d, 999, 1)


def test_product_with_lines_cannot_be_deleted(db):
    p = add_product(db)
    add_line(db, add_doc(db, "П-1", "in"), p, 1)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("DELETE FROM products WHERE id = ?", (p,))


def test_stock_view_counts_only_posted(db):
    a = add_product(db, "A-1")
    b = add_product(db, "B-1")
    add_product(db, "C-1")  # без движений
    add_line(db, add_doc(db, "П-1", "in", "posted"), a, 10)
    add_line(db, add_doc(db, "Р-1", "out", "posted"), a, 3)
    add_line(db, add_doc(db, "Р-2", "out", "draft"), a, 5)
    add_line(db, add_doc(db, "П-2", "in", "cancelled"), a, 100)
    add_line(db, add_doc(db, "П-3", "in", "draft"), b, 4)
    stock = dict(db.execute("SELECT product_id, quantity FROM stock_balances").fetchall())
    assert stock == {a: 7, b: 0, 3: 0}


def test_pages_render(client):
    for url in ["/", "/products", "/documents", "/stock", "/movements"]:
        resp = client.get(url)
        assert resp.status_code == 200
        assert "Склад" in resp.get_data(as_text=True)
