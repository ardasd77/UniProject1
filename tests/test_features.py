"""Дополнительные функции: сводка на главной, порог остатка, график движений,
печатная форма и копирование документа."""
import sqlite3

import pytest

from app import chart, services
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


# --- 3. график движений -------------------------------------------------------


def make_card(opening, rows, date_from="2026-01-01", date_to="2026-01-05"):
    return {"date_from": date_from, "date_to": date_to, "opening": opening,
            "rows": [{"doc_date": d, "qty_in": i, "qty_out": o} for d, i, o in rows]}


def test_daily_balances():
    card = make_card(5, [("2026-01-02", 10, 0), ("2026-01-02", 0, 3),
                         ("2026-01-04", 0, 12)])
    days = chart.daily_balances(card)
    assert [d["date"] for d in days][0] == "2026-01-01" and len(days) == 5
    assert [d["balance"] for d in days] == [5, 12, 12, 0, 0]
    assert (days[1]["qty_in"], days[1]["qty_out"]) == (10, 3)


def test_chart_geometry_and_threshold():
    card = make_card(0, [("2026-01-03", 40, 0)])
    c = chart.build_balance_chart(card, min_stock=50)
    assert c["y_ticks"][0]["value"] == 0 and c["y_ticks"][-1]["value"] >= 50
    assert c["min_y"] is not None and c["top"] <= c["min_y"] <= c["bottom"]
    assert c["path"].startswith("M") and c["path"].count("H") == 5
    assert [d["moved"] for d in c["days"]] == [False, False, True, False, False]


def test_chart_skipped_for_long_period():
    card = make_card(0, [], "2024-01-01", "2026-01-01")
    assert chart.build_balance_chart(card) is None


def test_movements_page_has_chart(client, db):
    a = add_product(db, "A-1", "Болт")
    doc(db, "in", (a, 7))
    html = client.get(f"/movements?product_id={a}").get_data(as_text=True)
    assert 'id="balance-chart"' in html and "<svg" in html
    assert 'data-balance="7"' in html
    html = client.get(f"/movements?product_id={a}&date_from=2020-01-01").get_data(as_text=True)
    assert "График строится за период до 366 дней" in html


# --- 5. печатная форма --------------------------------------------------------

def test_print_form(client, db):
    a = add_product(db, "A-1", "Болт")
    b = add_product(db, "B-2", "Гайка")
    doc_id = doc(db, "in", (a, 7), (b, 3))
    html = client.get(f"/documents/{doc_id}/print").get_data(as_text=True)
    assert "Приходная накладная № П-0001" in html
    assert "Болт" in html and "Гайка" in html and ">10<" in html  # итого 7 + 3
    assert "window.print()" in html and "ЧЕРНОВИК" not in html
    assert "Принял (кладовщик)" in html
    assert f"/documents/{doc_id}/print" in client.get(f"/documents/{doc_id}").get_data(as_text=True)


def test_print_form_marks_draft_and_cancelled(client, db):
    a = add_product(db, "A-1", "Болт")
    draft = doc(db, "in", (a, 1), post=False)
    assert "ЧЕРНОВИК" in client.get(f"/documents/{draft}/print").get_data(as_text=True)
    services.cancel_document(db, draft)
    assert "ОТМЕНЁН" in client.get(f"/documents/{draft}/print").get_data(as_text=True)
    assert client.get("/documents/999/print").status_code == 404


# --- 6. копирование документа -------------------------------------------------

def test_copy_document(db):
    a = add_product(db, "A-1", "Болт")
    b = add_product(db, "B-2", "Гайка")
    src = services.create_document(db, "in", [{"product_id": a, "quantity": 5},
                                              {"product_id": b, "quantity": 2}],
                                   comment="Поставка")
    services.post_document(db, src)
    db.execute("UPDATE documents SET doc_date = '2026-01-10' WHERE id = ?", (src,))
    db.commit()
    new_id, skipped = services.copy_document(db, src)
    new = services.get_document(db, new_id)
    assert skipped == [] and new_id != src
    assert new["status"] == "draft" and new["doc_type"] == "in"
    assert new["doc_date"] == services.today() and new["number"] == "П-0002"
    assert new["comment"] == "Поставка"
    assert [(l["sku"], l["quantity"]) for l in new["lines"]] == [("A-1", 5), ("B-2", 2)]
    assert services.get_change_log(db, "document", new_id)[0]["details"]["copied_from"] == "П-0001"
    assert services.get_balance(db, a) == 5          # копия-черновик остаток не меняет
    assert services.get_document(db, src)["status"] == "posted"


def test_copy_skips_inactive_products(db):
    a = add_product(db, "A-1", "Болт")
    b = add_product(db, "B-2", "Гайка")
    src = doc(db, "in", (a, 1), (b, 1), post=False)
    services.update_product(db, b, "B-2", "Гайка", False)
    new_id, skipped = services.copy_document(db, src)
    assert skipped == ["B-2"]
    assert [l["sku"] for l in services.get_document(db, new_id)["lines"]] == ["A-1"]
    services.update_product(db, a, "A-1", "Болт", False)
    with pytest.raises(services.WarehouseError, match="все товары в нём неактивны"):
        services.copy_document(db, src)


def test_copy_cancelled_document_screen(client, db):
    a = add_product(db, "A-1", "Болт")
    src = doc(db, "out", (a, 1), post=False)
    services.cancel_document(db, src)
    html = client.get(f"/documents/{src}").get_data(as_text=True)
    assert f"/documents/{src}/copy" in html
    resp = client.post(f"/documents/{src}/copy")
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/documents/2/edit")
    html = client.get("/documents/2/edit").get_data(as_text=True)
    assert "копия Р-0001" in html
    assert "как копия Р-0001" in client.get("/documents/2").get_data(as_text=True)
    assert client.post("/documents/999/copy").status_code == 404


# --- запуск на Windows --------------------------------------------------------

def test_start_bat_has_windows_line_endings():
    from pathlib import Path
    data = (Path(__file__).parent.parent / "start.bat").read_bytes()
    assert data.count(b"\n") == data.count(b"\r\n") > 0   # cmd.exe ломается на LF
    assert b"run.py --open" in data
