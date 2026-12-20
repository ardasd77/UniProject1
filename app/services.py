"""Бизнес-логика складских документов (ТЗ №22).

Функции принимают соединение sqlite3 и не зависят от Flask, поэтому их
можно вызывать из маршрутов, CLI-команд и тестов одинаково.

Правила:
- документ создаётся текущей датой (по Москве), ввод задним числом запрещён;
- количество — целое > 0, товар в документе не повторяется;
- проведение проверяет все строки и меняет статус одной транзакцией;
  повторное проведение ничего не делает;
- остаток не может стать отрицательным ни при расходе, ни при отмене прихода;
- отменённый документ нельзя редактировать и проводить;
- каждое изменение документа пишется в журнал change_log.

Остатки нигде не хранятся: они считаются представлением stock_balances по
проведённым документам, поэтому «провести» = сменить статус на posted.
"""
import json
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    MOSCOW = ZoneInfo("Europe/Moscow")
except Exception:  # на Windows без пакета tzdata базы поясов нет
    MOSCOW = timezone(timedelta(hours=3), "MSK")  # с 2014 года Москва = UTC+3

DOC_TYPES = {"in": "Приход", "out": "Расход"}
NUMBER_PREFIX = {"in": "П", "out": "Р"}
STATUSES = {"draft": "Черновик", "posted": "Проведён", "cancelled": "Отменён"}


class WarehouseError(ValueError):
    """Ошибка бизнес-правила. message — текст для пользователя на русском.

    field — имя поля формы, рядом с которым показать ошибку (если есть),
    problems — список подробностей (например, строки с нехваткой остатка).
    """

    def __init__(self, message, field=None, problems=None):
        super().__init__(message)
        self.message = message
        self.field = field
        self.problems = problems or []


# --- служебное ---------------------------------------------------------------

def today():
    """Текущая дата по Москве (YYYY-MM-DD)."""
    return datetime.now(MOSCOW).date().isoformat()


def now_utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")


@contextmanager
def transaction(conn):
    """Одна транзакция: всё или ничего.

    BEGIN IMMEDIATE сразу берёт блокировку записи, поэтому проверки
    остатков и смена статуса видят одно и то же состояние БД.
    """
    if conn.in_transaction:
        raise RuntimeError("Есть незавершённая транзакция — сначала commit/rollback")
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.rollback()
        raise
    else:
        conn.commit()


def log_change(conn, entity, entity_id, action, details=None):
    conn.execute(
        "INSERT INTO change_log (changed_at, entity, entity_id, action, details) "
        "VALUES (?, ?, ?, ?, ?)",
        (now_utc(), entity, entity_id, action,
         json.dumps(details, ensure_ascii=False) if details is not None else None),
    )


def _parse_quantity(raw, line_no):
    """Количество: целое > 0. Принимает int или строку из формы."""
    if isinstance(raw, bool):
        raw = None
    if isinstance(raw, str):
        raw = raw.strip()
        if raw.isdigit():
            raw = int(raw)
    if not isinstance(raw, int) or raw <= 0:
        raise WarehouseError(
            f"Строка {line_no}: количество должно быть целым числом больше 0",
            field=f"lines-{line_no}-quantity",
        )
    return raw


def _validate_lines(conn, lines):
    """Проверяет строки документа и возвращает [(product_id, quantity), ...]."""
    if not lines:
        raise WarehouseError("Добавьте в документ хотя бы одну строку", field="lines")
    result, seen = [], set()
    for no, line in enumerate(lines, start=1):
        try:
            product_id = int(line["product_id"])
        except (KeyError, TypeError, ValueError):
            raise WarehouseError(f"Строка {no}: выберите товар",
                                 field=f"lines-{no}-product_id") from None
        quantity = _parse_quantity(line.get("quantity"), no)
        product = conn.execute(
            "SELECT sku, is_active FROM products WHERE id = ?", (product_id,)
        ).fetchone()
        if product is None:
            raise WarehouseError(f"Строка {no}: товар не найден",
                                 field=f"lines-{no}-product_id")
        if not product["is_active"]:
            raise WarehouseError(f"Строка {no}: товар {product['sku']} неактивен",
                                 field=f"lines-{no}-product_id")
        if product_id in seen:
            raise WarehouseError(
                f"Строка {no}: товар {product['sku']} уже есть в документе — "
                "объедините количество в одну строку",
                field=f"lines-{no}-product_id",
            )
        seen.add(product_id)
        result.append((product_id, quantity))
    return result


def _next_number(conn, doc_type):
    prefix = NUMBER_PREFIX[doc_type]
    n = conn.execute(
        "SELECT COUNT(*) FROM documents WHERE doc_type = ?", (doc_type,)
    ).fetchone()[0] + 1
    while conn.execute("SELECT 1 FROM documents WHERE number = ?",
                       (f"{prefix}-{n:04d}",)).fetchone():
        n += 1
    return f"{prefix}-{n:04d}"


def _get_doc_row(conn, doc_id):
    doc = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
    if doc is None:
        raise WarehouseError("Документ не найден")
    return doc


def _balances(conn, product_ids):
    if not product_ids:
        return {}
    marks = ",".join("?" * len(product_ids))
    rows = conn.execute(
        f"SELECT product_id, quantity FROM stock_balances WHERE product_id IN ({marks})",
        list(product_ids),
    ).fetchall()
    return {r["product_id"]: r["quantity"] for r in rows}


def _check_shortage(conn, doc_id, prefix):
    """Проверяет, что вычитание строк документа не уведёт остаток в минус.

    Проверяются все строки сразу, в ошибке перечисляются все проблемные.
    """
    lines = conn.execute(
        "SELECT l.product_id, l.quantity, p.sku, p.name FROM document_lines l "
        "JOIN products p ON p.id = l.product_id WHERE l.document_id = ? ORDER BY l.id",
        (doc_id,),
    ).fetchall()
    stock = _balances(conn, [l["product_id"] for l in lines])
    problems = [
        {"product_id": l["product_id"], "sku": l["sku"], "name": l["name"],
         "required": l["quantity"], "available": stock.get(l["product_id"], 0)}
        for l in lines if stock.get(l["product_id"], 0) < l["quantity"]
    ]
    if problems:
        details = "; ".join(
            f"{p['sku']} «{p['name']}»: нужно {p['required']}, на складе {p['available']}"
            for p in problems
        )
        raise WarehouseError(f"{prefix}: не хватает остатка — {details}",
                             problems=problems)


# --- документы ----------------------------------------------------------------

def create_document(conn, doc_type, lines, comment=None, number=None):
    """Создаёт черновик документа текущей датой. Возвращает id."""
    if doc_type not in DOC_TYPES:
        raise WarehouseError("Тип документа: приход или расход", field="doc_type")
    comment = (comment or "").strip() or None
    number = (number or "").strip() or None
    with transaction(conn):
        parsed = _validate_lines(conn, lines)
        if number is None:
            number = _next_number(conn, doc_type)
        elif conn.execute("SELECT 1 FROM documents WHERE number = ?", (number,)).fetchone():
            raise WarehouseError(f"Документ с номером {number} уже есть", field="number")
        doc_id = conn.execute(
            "INSERT INTO documents (number, doc_date, doc_type, status, comment, created_at) "
            "VALUES (?, ?, ?, 'draft', ?, ?)",
            (number, today(), doc_type, comment, now_utc()),
        ).lastrowid
        conn.executemany(
            "INSERT INTO document_lines (document_id, product_id, quantity) VALUES (?, ?, ?)",
            [(doc_id, pid, qty) for pid, qty in parsed],
        )
        log_change(conn, "document", doc_id, "create", {
            "number": number, "doc_type": doc_type, "comment": comment,
            "lines": [{"product_id": pid, "quantity": qty} for pid, qty in parsed],
        })
    return doc_id


def update_document(conn, doc_id, lines=None, comment=None):
    """Меняет строки и/или комментарий. Только для черновиков.

    Проведённый документ сначала нужно отменить; отменённый не редактируется.
    """
    with transaction(conn):
        doc = _get_doc_row(conn, doc_id)
        if doc["status"] == "cancelled":
            raise WarehouseError("Отменённый документ нельзя редактировать")
        if doc["status"] == "posted":
            raise WarehouseError("Проведённый документ нельзя редактировать — "
                                 "сначала отмените его")
        details = {}
        if comment is not None:
            comment = comment.strip() or None
            conn.execute("UPDATE documents SET comment = ? WHERE id = ?", (comment, doc_id))
            details["comment"] = comment
        if lines is not None:
            parsed = _validate_lines(conn, lines)
            conn.execute("DELETE FROM document_lines WHERE document_id = ?", (doc_id,))
            conn.executemany(
                "INSERT INTO document_lines (document_id, product_id, quantity) "
                "VALUES (?, ?, ?)",
                [(doc_id, pid, qty) for pid, qty in parsed],
            )
            details["lines"] = [{"product_id": pid, "quantity": qty} for pid, qty in parsed]
        if details:
            log_change(conn, "document", doc_id, "update", details)


def post_document(conn, doc_id):
    """Проводит черновик. Возвращает True, если документ проведён сейчас,
    и False, если он уже был проведён (повторное проведение ничего не меняет).

    Дата документа при проведении ставится текущей: черновик, созданный
    вчера, не может задним числом изменить вчерашние остатки.
    """
    with transaction(conn):
        doc = _get_doc_row(conn, doc_id)
        if doc["status"] == "posted":
            return False
        if doc["status"] == "cancelled":
            raise WarehouseError("Отменённый документ нельзя провести повторно")
        if not conn.execute("SELECT 1 FROM document_lines WHERE document_id = ?",
                            (doc_id,)).fetchone():
            raise WarehouseError("В документе нет строк")
        if doc["doc_type"] == "out":
            _check_shortage(conn, doc_id, "Нельзя провести расход")
        details = {"number": doc["number"]}
        new_date = today()
        if doc["doc_date"] != new_date:
            details["doc_date"] = [doc["doc_date"], new_date]
        conn.execute(
            "UPDATE documents SET status = 'posted', posted_at = ?, doc_date = ? "
            "WHERE id = ? AND status = 'draft'",
            (now_utc(), new_date, doc_id),
        )
        log_change(conn, "document", doc_id, "post", details)
    return True


def cancel_document(conn, doc_id):
    """Отменяет документ (черновик или проведённый).

    Отмена прихода блокируется, если остаток какого-либо товара станет
    отрицательным. Возвращает False, если документ уже отменён.
    """
    with transaction(conn):
        doc = _get_doc_row(conn, doc_id)
        if doc["status"] == "cancelled":
            return False
        if doc["status"] == "posted" and doc["doc_type"] == "in":
            _check_shortage(conn, doc_id, "Нельзя отменить приход, остаток станет отрицательным")
        conn.execute(
            "UPDATE documents SET status = 'cancelled', cancelled_at = ? WHERE id = ?",
            (now_utc(), doc_id),
        )
        log_change(conn, "document", doc_id, "cancel",
                   {"number": doc["number"], "previous_status": doc["status"]})
    return True


def get_document(conn, doc_id):
    """Шапка документа и его строки (dict)."""
    doc = dict(_get_doc_row(conn, doc_id))
    doc["lines"] = [dict(r) for r in conn.execute(
        "SELECT l.id, l.product_id, p.sku, p.name, p.unit, l.quantity "
        "FROM document_lines l JOIN products p ON p.id = l.product_id "
        "WHERE l.document_id = ? ORDER BY l.id", (doc_id,))]
    return doc


def list_documents(conn, doc_type=None, status=None):
    sql = ("SELECT d.*, (SELECT COALESCE(SUM(quantity), 0) FROM document_lines "
           "WHERE document_id = d.id) AS total_quantity FROM documents d WHERE 1 = 1")
    params = []
    if doc_type:
        sql += " AND d.doc_type = ?"
        params.append(doc_type)
    if status:
        sql += " AND d.status = ?"
        params.append(status)
    sql += " ORDER BY d.doc_date DESC, d.id DESC"
    return [dict(r) for r in conn.execute(sql, params)]


# --- отчёты -------------------------------------------------------------------

def get_stock(conn, search=None, include_inactive=True):
    """Текущие остатки по товарам. search — подстрока артикула или названия."""
    sql = ("SELECT p.id AS product_id, p.sku, p.name, p.unit, p.is_active, s.quantity "
           "FROM products p JOIN stock_balances s ON s.product_id = p.id WHERE 1 = 1")
    params = []
    if search:
        sql += " AND (p.sku LIKE ? ESCAPE '\\' OR p.name LIKE ? ESCAPE '\\')"
        pattern = "%" + search.strip().replace("\\", "\\\\").replace("%", "\\%") \
            .replace("_", "\\_") + "%"
        params += [pattern, pattern]
    if not include_inactive:
        sql += " AND p.is_active = 1"
    sql += " ORDER BY p.sku"
    return [dict(r) for r in conn.execute(sql, params)]


def get_balance(conn, product_id):
    row = conn.execute("SELECT quantity FROM stock_balances WHERE product_id = ?",
                       (product_id,)).fetchone()
    if row is None:
        raise WarehouseError("Товар не найден")
    return row["quantity"]


def _check_date(value, field):
    try:
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except (TypeError, ValueError):
        raise WarehouseError("Дата в формате ГГГГ-ММ-ДД", field=field) from None
    return value


def get_movements(conn, product_id, date_from, date_to):
    """Карточка движений товара за период (границы включительно).

    Возвращает dict: opening — остаток на начало, rows — движения с
    нарастающим остатком, total_in / total_out, closing — остаток на конец.
    Учитываются только проведённые документы.
    """
    _check_date(date_from, "date_from")
    _check_date(date_to, "date_to")
    if date_from > date_to:
        raise WarehouseError("Начало периода позже конца", field="date_from")
    if conn.execute("SELECT 1 FROM products WHERE id = ?", (product_id,)).fetchone() is None:
        raise WarehouseError("Товар не найден")
    signed = "CASE d.doc_type WHEN 'in' THEN l.quantity ELSE -l.quantity END"
    opening = conn.execute(
        f"SELECT COALESCE(SUM({signed}), 0) FROM document_lines l "
        "JOIN documents d ON d.id = l.document_id "
        "WHERE l.product_id = ? AND d.status = 'posted' AND d.doc_date < ?",
        (product_id, date_from),
    ).fetchone()[0]
    rows, balance, total_in, total_out = [], opening, 0, 0
    for r in conn.execute(
        "SELECT d.id AS document_id, d.number, d.doc_date, d.doc_type, l.quantity "
        "FROM document_lines l JOIN documents d ON d.id = l.document_id "
        "WHERE l.product_id = ? AND d.status = 'posted' AND d.doc_date BETWEEN ? AND ? "
        "ORDER BY d.doc_date, d.posted_at, d.id",
        (product_id, date_from, date_to),
    ):
        qty_in = r["quantity"] if r["doc_type"] == "in" else 0
        qty_out = r["quantity"] if r["doc_type"] == "out" else 0
        balance += qty_in - qty_out
        total_in += qty_in
        total_out += qty_out
        rows.append({**dict(r), "qty_in": qty_in, "qty_out": qty_out, "balance": balance})
    return {"product_id": product_id, "date_from": date_from, "date_to": date_to,
            "opening": opening, "rows": rows, "total_in": total_in,
            "total_out": total_out, "closing": balance}


def get_change_log(conn, entity=None, entity_id=None, limit=200):
    sql = "SELECT * FROM change_log WHERE 1 = 1"
    params = []
    if entity:
        sql += " AND entity = ?"
        params.append(entity)
    if entity_id is not None:
        sql += " AND entity_id = ?"
        params.append(entity_id)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    result = []
    for r in conn.execute(sql, params):
        item = dict(r)
        item["details"] = json.loads(item["details"]) if item["details"] else None
        result.append(item)
    return result
