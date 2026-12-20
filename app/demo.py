"""Демонстрационные данные: flask --app app load-demo.

15 товаров, 8 проведённых приходов и 8 проведённых расходов за последние
две недели; у товара DEMO-015 остаток 0. Все данные вымышленные (учебные).

Команда идемпотентна: товары ищутся по артикулу, документы по номеру,
и то, что уже есть, повторно не создаётся. Команда ничего не удаляет и
не меняет существующие записи.

Документы с прошлыми датами вставляются только этой командой, чтобы на
экране «Движения товара» было что показать за период. Через интерфейс
документ по-прежнему можно создать и провести только текущей датой.
"""
from datetime import date, datetime, time, timedelta, timezone

import click
from flask.cli import with_appcontext

from .db import get_db, init_db
from .services import MOSCOW, WarehouseError, log_change, today, transaction

PRODUCTS = [
    ("DEMO-001", "Болт М8×40"),
    ("DEMO-002", "Гайка М8"),
    ("DEMO-003", "Шайба 8 мм"),
    ("DEMO-004", "Саморез 4,2×32"),
    ("DEMO-005", "Дюбель 6×40"),
    ("DEMO-006", "Перчатки рабочие"),
    ("DEMO-007", "Лента малярная 48 мм"),
    ("DEMO-008", "Клей монтажный 310 мл"),
    ("DEMO-009", "Стяжка кабельная 200 мм"),
    ("DEMO-010", "Рулетка 5 м"),
    ("DEMO-011", "Изолента ПВХ 19 мм"),
    ("DEMO-012", "Сверло по бетону 6 мм"),
    ("DEMO-013", "Хомут 16–25 мм"),
    ("DEMO-014", "Отвёртка крестовая PH2"),
    ("DEMO-015", "Фонарь налобный"),
]

# Минимальный остаток (порог «мало»): у DEMO-010, DEMO-014, DEMO-015 остаток ниже него
MIN_STOCK = {"DEMO-010": 15, "DEMO-014": 8, "DEMO-012": 5, "DEMO-015": 2}

# (номер, тип, дней назад, [(артикул, количество), ...])
DOCUMENTS = [
    ("ДЕМО-П-01", "in", 14, [("DEMO-001", 50), ("DEMO-002", 40), ("DEMO-003", 100),
                             ("DEMO-004", 30), ("DEMO-005", 20)]),
    ("ДЕМО-П-02", "in", 13, [("DEMO-006", 25), ("DEMO-007", 60), ("DEMO-008", 15),
                             ("DEMO-009", 200), ("DEMO-010", 12)]),
    ("ДЕМО-П-03", "in", 12, [("DEMO-011", 40), ("DEMO-012", 18), ("DEMO-013", 35),
                             ("DEMO-014", 10), ("DEMO-015", 6)]),
    ("ДЕМО-Р-01", "out", 11, [("DEMO-001", 15), ("DEMO-003", 40)]),
    ("ДЕМО-П-04", "in", 10, [("DEMO-001", 20), ("DEMO-003", 50)]),
    ("ДЕМО-Р-02", "out", 9, [("DEMO-002", 10), ("DEMO-009", 120)]),
    ("ДЕМО-П-05", "in", 8, [("DEMO-002", 15), ("DEMO-009", 100)]),
    ("ДЕМО-Р-03", "out", 7, [("DEMO-015", 6), ("DEMO-006", 5)]),
    ("ДЕМО-Р-04", "out", 7, [("DEMO-004", 12), ("DEMO-008", 3)]),
    ("ДЕМО-П-06", "in", 6, [("DEMO-004", 10), ("DEMO-007", 20)]),
    ("ДЕМО-Р-05", "out", 5, [("DEMO-007", 30), ("DEMO-010", 2)]),
    ("ДЕМО-П-07", "in", 4, [("DEMO-011", 15), ("DEMO-013", 10)]),
    ("ДЕМО-Р-06", "out", 3, [("DEMO-011", 20), ("DEMO-013", 8)]),
    ("ДЕМО-П-08", "in", 2, [("DEMO-005", 10), ("DEMO-012", 5)]),
    ("ДЕМО-Р-07", "out", 1, [("DEMO-001", 10), ("DEMO-014", 4)]),
    ("ДЕМО-Р-08", "out", 1, [("DEMO-009", 50), ("DEMO-012", 3)]),
]

COMMENT = {"in": "Учебные данные: поступление от вымышленного поставщика",
           "out": "Учебные данные: отгрузка вымышленному покупателю"}


def load_demo(conn):
    """Добавляет недостающие демо-записи. Возвращает (товаров, документов) добавлено."""
    base = date.fromisoformat(today())
    added_products = added_docs = 0
    with transaction(conn):
        ids = {}
        for sku, name in PRODUCTS:
            row = conn.execute("SELECT id FROM products WHERE sku = ?", (sku,)).fetchone()
            if row is None:
                min_stock = MIN_STOCK.get(sku, 0)
                pid = conn.execute(
                    "INSERT INTO products (sku, name, min_stock) VALUES (?, ?, ?)",
                    (sku, name, min_stock)).lastrowid
                log_change(conn, "product", pid, "create",
                           {"sku": sku, "name": name, "min_stock": min_stock, "demo": True})
                added_products += 1
            else:
                pid = row["id"]
            ids[sku] = pid

        for seq, (number, doc_type, days_ago, lines) in enumerate(DOCUMENTS):
            if conn.execute("SELECT 1 FROM documents WHERE number = ?",
                            (number,)).fetchone():
                continue
            doc_date = base - timedelta(days=days_ago)
            # время проведения задаёт порядок документов внутри одного дня
            stamp = _stamp(doc_date, 9, seq)
            doc_id = conn.execute(
                "INSERT INTO documents (number, doc_date, doc_type, status, comment, "
                "created_at, posted_at) VALUES (?, ?, ?, 'posted', ?, ?, ?)",
                (number, doc_date.isoformat(), doc_type, COMMENT[doc_type], stamp, stamp),
            ).lastrowid
            conn.executemany(
                "INSERT INTO document_lines (document_id, product_id, quantity) "
                "VALUES (?, ?, ?)",
                [(doc_id, ids[sku], qty) for sku, qty in lines],
            )
            log_change(conn, "document", doc_id, "post",
                       {"number": number, "demo": True})
            added_docs += 1

        negative = conn.execute(
            "SELECT p.sku, s.quantity FROM stock_balances s "
            "JOIN products p ON p.id = s.product_id WHERE s.quantity < 0").fetchall()
        if negative:
            raise WarehouseError(
                "Демо-данные не загружены: остаток стал бы отрицательным у "
                + ", ".join(f"{r['sku']} ({r['quantity']})" for r in negative))
    return added_products, added_docs


def _stamp(doc_date, hour, minute):
    """Момент doc_date hour:minute по Москве в формате БД (UTC, +00:00)."""
    moment = datetime.combine(doc_date, time(hour, minute), MOSCOW)
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")


@click.command("load-demo")
@with_appcontext
def load_demo_command():
    """Загрузить учебные демо-данные (повторный запуск не создаёт дублей)."""
    try:
        init_db()
        products, docs = load_demo(get_db())
    except WarehouseError as e:
        raise click.ClickException(e.message) from None
    if products or docs:
        click.echo(f"Добавлено: товаров {products}, документов {docs}.")
    else:
        click.echo("Демо-данные уже загружены, ничего не добавлено.")
