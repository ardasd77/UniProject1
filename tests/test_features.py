"""Дополнительные функции: сводка на главной, порог остатка, график движений,
печатная форма и копирование документа."""
from app import services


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
