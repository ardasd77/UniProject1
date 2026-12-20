"""Дополнительные функции: сводка на главной, порог остатка, график движений,
печатная форма и копирование документа."""
import sqlite3

import pytest

from app import services
from app.db import connect, upgrade_db


def add_product(db, sku, name, active=True):
    return services.create_product(db, sku, name, active)


def doc(db, doc_type, *lines, post=True):
    doc_id = services.create_document(
        db, doc_type, [{"product_id": p, "quantity": q} for p, q in lines])
    if post:
        services.post_document(db, doc_id)
    return doc_id


# --- 1. сводка на главной -----------------------------------------------------

def test_summary_counts(db):
    a = add_product(db, "A-1", "Болт")
    b = add_product(db, "B-2", "Гайка")
    add_product(db, "Z-9", "Шайба")                 # активный, остаток 0
    add_product(db, "OLD", "Старый", active=False)  # неактивный не считается закончившимся
    doc(db, "in", (a, 5), (b, 2))
    doc(db, "out", (b, 2))                          # B-2 закончился
    draft = doc(db, "in", (a, 1), post=False)
    s = services.get_summary(db)
    assert s["products"] == 4 and s["active_products"] == 3
    assert [d["id"] for d in s["drafts"]] == [draft]
    assert s["drafts"][0]["total_quantity"] == 1
    assert [p["sku"] for p in s["out_of_stock"]] == ["B-2", "Z-9"]
    assert len(s["recent_documents"]) == 3
    assert s["recent_documents"][0]["id"] == draft  # новые сверху


def test_summary_recent_limit(db):
    a = add_product(db, "A-1", "Болт")
    for _ in range(7):
        doc(db, "in", (a, 1))
    assert len(services.get_summary(db)["recent_documents"]) == 5


def test_index_page(client, db):
    a = add_product(db, "A-1", "Болт")
    add_product(db, "Z-9", "Шайба")
    doc(db, "in", (a, 3), post=False)
    html = client.get("/").get_data(as_text=True)
    assert "Ждут проведения" in html and "П-0001" in html
    assert "Закончились" in html and "Z-9" in html
    assert "Последние документы" in html


def test_index_empty(client):
    html = client.get("/").get_data(as_text=True)
    assert "Справочник пуст" in html


# --- 2. порог «мало на складе» ------------------------------------------------

def test_min_stock_saved_and_logged(db):
    a = services.create_product(db, "A-1", "Болт", min_stock="5")
    assert services.get_product(db, a)["min_stock"] == 5
    services.update_product(db, a, "A-1", "Болт", True, min_stock=8)
    assert services.get_product(db, a)["min_stock"] == 8
    log = services.get_change_log(db, "product", a)
    assert log[0]["details"] == {"min_stock": [5, 8]}
    # без min_stock прежнее значение сохраняется
    services.update_product(db, a, "A-1", "Болт М8", True)
    assert services.get_product(db, a)["min_stock"] == 8


@pytest.mark.parametrize("value", ["-1", "2.5", "abc", 2_000_000])
def test_min_stock_validation(db, value):
    with pytest.raises(services.WarehouseError) as e:
        services.create_product(db, "A-1", "Болт", min_stock=value)
    assert e.value.field == "min_stock"


def test_min_stock_empty_means_zero(db):
    a = services.create_product(db, "A-1", "Болт", min_stock="")
    assert services.get_product(db, a)["min_stock"] == 0


def test_low_stock_filter_and_flag(db):
    a = services.create_product(db, "A-1", "Болт", min_stock=10)   # 4 < 10 → мало
    b = services.create_product(db, "B-2", "Гайка", min_stock=3)   # 3 = 3 → не мало
    c = services.create_product(db, "C-3", "Шайба")                 # минимум не задан
    doc(db, "in", (a, 4), (b, 3), (c, 1))
    rows = {r["sku"]: r for r in services.get_stock(db)}
    assert rows["A-1"]["low"] and not rows["B-2"]["low"] and not rows["C-3"]["low"]
    assert [r["sku"] for r in services.get_stock(db, balance="low")] == ["A-1"]
    s = services.get_summary(db)
    assert [p["sku"] for p in s["low_stock"]] == ["A-1"]


def test_low_stock_screen(client, db):
    a = services.create_product(db, "A-1", "Болт", min_stock=10)
    services.create_product(db, "B-2", "Гайка")
    doc(db, "in", (a, 4))
    html = client.get("/stock?balance=low").get_data(as_text=True)
    assert "A-1" in html and "B-2" not in html and "мало" in html
    assert 'class="low"' in html
    assert "Заканчиваются" in client.get("/").get_data(as_text=True)


def test_min_stock_form(client, db):
    resp = client.post("/products/new", data={"sku": "A-1", "name": "Болт",
                                              "is_active": "1", "min_stock": "-3"})
    assert resp.status_code == 400
    assert "целое число от 0" in resp.get_data(as_text=True)
    client.post("/products/new", data={"sku": "A-1", "name": "Болт",
                                       "is_active": "1", "min_stock": "7"})
    assert services.get_stock(db)[0]["min_stock"] == 7


def test_old_database_gets_min_stock_column(tmp_path):
    path = tmp_path / "old.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE products (id INTEGER PRIMARY KEY, sku TEXT NOT NULL UNIQUE, "
                 "name TEXT NOT NULL, unit TEXT NOT NULL DEFAULT 'шт', "
                 "is_active INTEGER NOT NULL DEFAULT 1, created_at TEXT) STRICT")
    conn.execute("INSERT INTO products (sku, name) VALUES ('A-1', 'Болт')")
    conn.commit()
    conn.close()
    conn = connect(path)
    upgrade_db(conn)
    upgrade_db(conn)  # повторный запуск ничего не ломает
    assert conn.execute("SELECT min_stock FROM products").fetchone()[0] == 0
    conn.close()
