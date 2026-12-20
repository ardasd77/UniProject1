"""Проведение и отмена документов, включая сценарии приёмки из ТЗ."""
import pytest

from app import create_app, services
from app.db import connect, get_db, init_db
from app.services import WarehouseError


def add_product(db, sku, name=None, active=1):
    pid = db.execute(
        "INSERT INTO products (sku, name, is_active) VALUES (?, ?, ?)",
        (sku, name or f"Товар {sku}", active),
    ).lastrowid
    db.commit()
    return pid


def receipt(db, *lines, post=True):
    doc = services.create_document(
        db, "in", [{"product_id": p, "quantity": q} for p, q in lines])
    if post:
        services.post_document(db, doc)
    return doc


def expense(db, *lines, post=True):
    doc = services.create_document(
        db, "out", [{"product_id": p, "quantity": q} for p, q in lines])
    if post:
        services.post_document(db, doc)
    return doc


def snapshot(db):
    """Всё состояние БД, кроме журнала, — чтобы убедиться, что ничего не изменилось."""
    return {
        t: [tuple(r) for r in db.execute(f"SELECT * FROM {t} ORDER BY id")]
        for t in ("products", "documents", "document_lines")
    }


@pytest.fixture
def a(db):
    return add_product(db, "A-1")


@pytest.fixture
def b(db):
    return add_product(db, "B-1")


# --- сценарии приёмки ---------------------------------------------------------

def test_acceptance_1_receipt_10_expense_3_gives_7(db, a):
    receipt(db, (a, 10))
    expense(db, (a, 3))
    assert services.get_balance(db, a) == 7


def test_acceptance_2_expense_8_of_7_rejected_without_partial_write_off(db, a, b):
    receipt(db, (a, 10), (b, 5))
    expense(db, (a, 3))
    doc = expense(db, (b, 2), (a, 8), post=False)  # первая строка сама по себе проходит
    before = snapshot(db)

    with pytest.raises(WarehouseError) as err:
        services.post_document(db, doc)

    assert "A-1" in err.value.message and "нужно 8, на складе 7" in err.value.message
    assert [p["sku"] for p in err.value.problems] == ["A-1"]
    assert snapshot(db) == before
    assert services.get_document(db, doc)["status"] == "draft"
    assert services.get_balance(db, a) == 7
    assert services.get_balance(db, b) == 5  # строка B не списана частично


def test_acceptance_3_cancel_receipt_blocked_and_repost_is_noop(db, a):
    rec = receipt(db, (a, 10))
    out = expense(db, (a, 3))

    with pytest.raises(WarehouseError) as err:
        services.cancel_document(db, rec)
    assert err.value.message.startswith("Нельзя отменить приход")
    assert services.get_document(db, rec)["status"] == "posted"
    assert services.get_balance(db, a) == 7

    # повторное «провести» — и для прихода, и для расхода
    assert services.post_document(db, rec) is False
    assert services.post_document(db, out) is False
    assert services.post_document(db, out) is False
    assert services.get_balance(db, a) == 7
    posts = [e for e in services.get_change_log(db, "document") if e["action"] == "post"]
    assert len(posts) == 2  # по одному на документ


def test_acceptance_4_data_survives_restart(tmp_path):
    path = str(tmp_path / "warehouse.sqlite3")
    config = {"TESTING": True, "DATABASE": path, "WTF_CSRF_ENABLED": False}

    app1 = create_app(config)
    with app1.app_context():
        init_db()
        db = get_db()
        a = add_product(db, "A-1")
        rec = receipt(db, (a, 10))
        expense(db, (a, 3))
        draft = expense(db, (a, 1), post=False)
        # ошибочный ввод: понятное сообщение и корректные данные не тронуты
        before = snapshot(db)
        with pytest.raises(WarehouseError, match="целым числом больше 0"):
            services.create_document(db, "out", [{"product_id": a, "quantity": "-5"}])
        with pytest.raises(WarehouseError, match="не хватает остатка"):
            expense(db, (a, 100))
        assert snapshot(db)["products"] == before["products"]
        assert snapshot(db)["document_lines"][:3] == before["document_lines"]

    # «закрыли программу»: новое приложение и новое соединение с тем же файлом
    app2 = create_app(config)
    with app2.app_context():
        init_db()  # повторная инициализация не стирает данные
        db = get_db()
        assert services.get_balance(db, a) == 7
        assert services.get_document(db, rec)["status"] == "posted"
        assert services.get_document(db, draft)["status"] == "draft"
        assert [r["quantity"] for r in services.get_stock(db)] == [7]
        moves = services.get_movements(db, a, services.today(), services.today())
        assert (moves["total_in"], moves["total_out"], moves["closing"]) == (10, 3, 7)
        # и с ними можно продолжать работать
        services.post_document(db, draft)
        assert services.get_balance(db, a) == 6

    conn = connect(path)  # проверка напрямую через SQLite, без приложения
    assert conn.execute("SELECT quantity FROM stock_balances WHERE product_id = ?",
                        (a,)).fetchone()[0] == 6
    conn.close()


# --- создание и редактирование ------------------------------------------------

def test_create_multiline_document(db, a, b):
    doc_id = services.create_document(
        db, "in", [{"product_id": a, "quantity": 4}, {"product_id": str(b), "quantity": "6"}],
        comment="  Начальные остатки  ")
    doc = services.get_document(db, doc_id)
    assert doc["status"] == "draft"
    assert doc["doc_date"] == services.today()
    assert doc["number"] == "П-0001"
    assert doc["comment"] == "Начальные остатки"
    assert [(l["sku"], l["quantity"]) for l in doc["lines"]] == [("A-1", 4), ("B-1", 6)]
    assert services.get_balance(db, a) == 0  # черновик не влияет на остаток


def test_numbers_are_sequential_per_type(db, a):
    numbers = [services.get_document(db, d)["number"] for d in (
        receipt(db, (a, 1), post=False), receipt(db, (a, 1), post=False),
        expense(db, (a, 1), post=False))]
    assert numbers == ["П-0001", "П-0002", "Р-0001"]


def test_duplicate_number_rejected(db, a):
    services.create_document(db, "in", [{"product_id": a, "quantity": 1}], number="X-1")
    with pytest.raises(WarehouseError, match="уже есть") as err:
        services.create_document(db, "in", [{"product_id": a, "quantity": 1}], number="X-1")
    assert err.value.field == "number"


@pytest.mark.parametrize("lines,message", [
    ([], "хотя бы одну строку"),
    ([{"product_id": 1, "quantity": 0}], "больше 0"),
    ([{"product_id": 1, "quantity": -3}], "больше 0"),
    ([{"product_id": 1, "quantity": 1.5}], "больше 0"),
    ([{"product_id": 1, "quantity": "2.0"}], "больше 0"),
    ([{"product_id": 1, "quantity": "abc"}], "больше 0"),
    ([{"product_id": 1, "quantity": True}], "больше 0"),
    ([{"product_id": 1}], "больше 0"),
    ([{"product_id": "", "quantity": 1}], "выберите товар"),
    ([{"product_id": 999, "quantity": 1}], "не найден"),
    ([{"product_id": 1, "quantity": 1}, {"product_id": 1, "quantity": 2}], "уже есть"),
])
def test_invalid_lines_rejected_without_changes(db, a, lines, message):
    receipt(db, (a, 5))
    before = snapshot(db)
    log_before = len(services.get_change_log(db))
    with pytest.raises(WarehouseError, match=message):
        services.create_document(db, "out", lines)
    assert snapshot(db) == before
    assert len(services.get_change_log(db)) == log_before


def test_error_points_to_line(db, a, b):
    with pytest.raises(WarehouseError) as err:
        services.create_document(db, "in", [{"product_id": a, "quantity": 1},
                                            {"product_id": b, "quantity": 0}])
    assert err.value.message.startswith("Строка 2:")
    assert err.value.field == "lines-2-quantity"


def test_unknown_type_rejected(db, a):
    with pytest.raises(WarehouseError, match="приход или расход"):
        services.create_document(db, "move", [{"product_id": a, "quantity": 1}])


def test_inactive_product_rejected(db):
    p = add_product(db, "OLD-1", active=0)
    with pytest.raises(WarehouseError, match="неактивен"):
        services.create_document(db, "in", [{"product_id": p, "quantity": 1}])


def test_update_draft(db, a, b):
    doc = receipt(db, (a, 1), post=False)
    services.update_document(db, doc, lines=[{"product_id": b, "quantity": 9}],
                             comment="исправлено")
    d = services.get_document(db, doc)
    assert [(l["product_id"], l["quantity"]) for l in d["lines"]] == [(b, 9)]
    assert d["comment"] == "исправлено"
    assert services.get_change_log(db, "document", doc)[0]["action"] == "update"


def test_update_with_invalid_lines_keeps_old_lines(db, a):
    doc = receipt(db, (a, 1), post=False)
    with pytest.raises(WarehouseError):
        services.update_document(db, doc, lines=[{"product_id": a, "quantity": 0}],
                                 comment="не сохранится")
    d = services.get_document(db, doc)
    assert [l["quantity"] for l in d["lines"]] == [1]
    assert d["comment"] is None


def test_posted_document_not_editable(db, a):
    doc = receipt(db, (a, 1))
    with pytest.raises(WarehouseError, match="сначала отмените"):
        services.update_document(db, doc, comment="x")


def test_cancelled_document_not_editable_nor_postable(db, a):
    doc = receipt(db, (a, 5))
    assert services.cancel_document(db, doc) is True
    with pytest.raises(WarehouseError, match="нельзя редактировать"):
        services.update_document(db, doc, lines=[{"product_id": a, "quantity": 1}])
    with pytest.raises(WarehouseError, match="нельзя провести повторно"):
        services.post_document(db, doc)
    assert services.cancel_document(db, doc) is False  # повторная отмена — без изменений
    assert services.get_balance(db, a) == 0


# --- проведение и отмена --------------------------------------------------------

def test_expense_cannot_go_negative_from_zero(db, a):
    doc = expense(db, (a, 1), post=False)
    with pytest.raises(WarehouseError, match="нужно 1, на складе 0"):
        services.post_document(db, doc)


def test_expense_all_shortages_listed(db, a, b):
    receipt(db, (a, 2))
    doc = expense(db, (a, 3), (b, 1), post=False)
    with pytest.raises(WarehouseError) as err:
        services.post_document(db, doc)
    assert [p["sku"] for p in err.value.problems] == ["A-1", "B-1"]


def test_expense_exactly_to_zero_allowed(db, a):
    receipt(db, (a, 4))
    expense(db, (a, 4))
    assert services.get_balance(db, a) == 0


def test_cancel_expense_returns_stock(db, a):
    receipt(db, (a, 10))
    out = expense(db, (a, 3))
    services.cancel_document(db, out)
    assert services.get_balance(db, a) == 10


def test_cancel_receipt_allowed_when_stock_suffices(db, a):
    receipt(db, (a, 10))
    rec2 = receipt(db, (a, 5))
    expense(db, (a, 8))
    services.cancel_document(db, rec2)  # 15 − 8 − 5 = 2 ≥ 0
    assert services.get_balance(db, a) == 2


def test_cancel_draft(db, a):
    doc = receipt(db, (a, 3), post=False)
    services.cancel_document(db, doc)
    assert services.get_document(db, doc)["status"] == "cancelled"
    assert services.get_balance(db, a) == 0


def test_post_moves_stale_draft_to_today(db, a):
    doc = receipt(db, (a, 3), post=False)
    db.execute("UPDATE documents SET doc_date = '2026-01-01' WHERE id = ?", (doc,))
    db.commit()
    services.post_document(db, doc)
    assert services.get_document(db, doc)["doc_date"] == services.today()
    assert services.get_change_log(db, "document", doc)[0]["details"]["doc_date"] == \
        ["2026-01-01", services.today()]


def test_missing_document(db):
    with pytest.raises(WarehouseError, match="не найден"):
        services.post_document(db, 12345)


def test_change_log_history(db, a):
    doc = receipt(db, (a, 10))
    services.cancel_document(db, doc)
    log = services.get_change_log(db, "document", doc)
    assert [e["action"] for e in reversed(log)] == ["create", "post", "cancel"]
    assert log[-1]["details"]["lines"] == [{"product_id": a, "quantity": 10}]
    assert log[0]["details"] == {"number": "П-0001", "previous_status": "posted"}
    assert all(e["changed_at"].endswith("+00:00") for e in log)


# --- отчёты ---------------------------------------------------------------------

def test_stock_report_and_search(db, a, b):
    z = add_product(db, "Z-9", "Пустая коробка")
    receipt(db, (a, 10), (b, 2))
    expense(db, (a, 3))
    stock = {r["sku"]: r["quantity"] for r in services.get_stock(db)}
    assert stock == {"A-1": 7, "B-1": 2, "Z-9": 0}
    assert [r["product_id"] for r in services.get_stock(db, search="коробка")] == [z]
    assert [r["sku"] for r in services.get_stock(db, search="b-")] == ["B-1"]
    assert services.get_stock(db, search="%") == []  # спецсимволы LIKE экранированы


def test_movements_card_for_period(db, a):
    rec = receipt(db, (a, 10))
    out = expense(db, (a, 3))
    expense(db, (a, 1), post=False)  # черновик не учитывается
    # раскладываем документы по датам, как будто они проведены в разные дни
    db.execute("UPDATE documents SET doc_date = '2026-12-01' WHERE id = ?", (rec,))
    db.execute("UPDATE documents SET doc_date = '2026-12-10' WHERE id = ?", (out,))
    db.commit()

    card = services.get_movements(db, a, "2026-12-01", "2026-12-10")  # границы включительно
    assert card["opening"] == 0
    assert [(r["qty_in"], r["qty_out"], r["balance"]) for r in card["rows"]] == \
        [(10, 0, 10), (0, 3, 7)]
    assert (card["total_in"], card["total_out"], card["closing"]) == (10, 3, 7)

    later = services.get_movements(db, a, "2026-12-02", "2026-12-31")
    assert (later["opening"], len(later["rows"]), later["closing"]) == (10, 1, 7)


@pytest.mark.parametrize("date_from,date_to,message", [
    ("01.12.2026", "2026-12-10", "ГГГГ-ММ-ДД"),
    ("2026-12-01", "2026-02-30", "ГГГГ-ММ-ДД"),
    ("2026-12-10", "2026-12-01", "позже"),
])
def test_movements_bad_period(db, a, date_from, date_to, message):
    with pytest.raises(WarehouseError, match=message):
        services.get_movements(db, a, date_from, date_to)
