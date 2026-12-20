"""Маршруты: товары, документы, остатки, движения товара и CSV-экспорт.

Маршруты только разбирают форму, вызывают функции из services.py и
показывают результат. Все бизнес-правила проверяются в services.py,
поэтому обойти их, отправив запрос в обход формы, нельзя.
"""
import csv
import io
from datetime import date

from flask import (Blueprint, Response, abort, flash, redirect, render_template,
                   request, url_for)

from . import chart as balance_chart, services
from .db import get_db
from .services import DOC_TYPES, STATUSES, STOCK_ACTIVE, STOCK_BALANCE, WarehouseError

bp = Blueprint("main", __name__)

DOC_FORM_ROWS = 3        # сколько пустых строк показать в новом документе


@bp.route("/")
def index():
    return render_template("index.html", summary=services.get_summary(get_db()))


# --- товары -------------------------------------------------------------------

def _choice(value, allowed):
    """Значение фильтра из запроса или "" (все), если оно не из списка."""
    return value if value in allowed else ""


@bp.route("/products")
def products():
    q = request.args.get("q", "").strip()
    active = _choice(request.args.get("active", ""), STOCK_ACTIVE)
    rows = services.list_products(get_db(), search=q, active=active or None)
    return render_template("products/list.html", rows=rows, q=q, active=active,
                           active_choices=STOCK_ACTIVE)


def _product_form_data():
    return {
        "sku": request.form.get("sku", ""),
        "name": request.form.get("name", ""),
        "is_active": request.form.get("is_active") == "1",
        "min_stock": request.form.get("min_stock", ""),
    }


@bp.route("/products/new", methods=["GET", "POST"])
def product_new():
    form, errors = {"sku": "", "name": "", "is_active": True, "min_stock": 0}, {}
    if request.method == "POST":
        form = _product_form_data()
        try:
            services.create_product(get_db(), **form)
        except WarehouseError as e:
            errors = getattr(e, "errors", None) or {e.field or "form": e.message}
        else:
            flash(f"Товар {form['sku'].strip()} добавлен", "ok")
            return redirect(url_for("main.products"))
    return render_template("products/form.html", form=form, errors=errors, product=None), \
        (400 if errors else 200)


def _load_product(product_id):
    try:
        return services.get_product(get_db(), product_id)
    except WarehouseError:
        abort(404)


@bp.route("/products/<int:product_id>/edit", methods=["GET", "POST"])
def product_edit(product_id):
    product = _load_product(product_id)
    form, errors = product, {}
    if request.method == "POST":
        form = _product_form_data()
        try:
            services.update_product(get_db(), product_id, **form)
        except WarehouseError as e:
            errors = getattr(e, "errors", None) or {e.field or "form": e.message}
        else:
            flash(f"Товар {form['sku'].strip()} сохранён", "ok")
            return redirect(url_for("main.products"))
    return render_template("products/form.html", form=form, errors=errors,
                           product=product), (400 if errors else 200)


@bp.route("/products/<int:product_id>/delete", methods=["GET", "POST"])
def product_delete(product_id):
    """GET — страница подтверждения, POST — удаление."""
    product = _load_product(product_id)
    if request.method == "POST":
        try:
            services.delete_product(get_db(), product_id)
        except WarehouseError as e:
            flash(e.message, "error")
        else:
            flash(f"Товар {product['sku']} удалён", "ok")
        return redirect(url_for("main.products"))
    return render_template("products/delete.html", product=product)


# --- документы ----------------------------------------------------------------

@bp.route("/documents")
def documents():
    doc_type = _choice(request.args.get("type", ""), DOC_TYPES)
    status = _choice(request.args.get("status", ""), STATUSES)
    rows = services.list_documents(get_db(), doc_type or None, status or None)
    return render_template("documents/list.html", rows=rows, doc_type=doc_type,
                           status=status)


def _active_products():
    return [dict(r) for r in get_db().execute(
        "SELECT id, sku, name FROM products WHERE is_active = 1 ORDER BY sku")]


def _lines_from_form():
    """Строки документа из формы. Полностью пустые строки пропускаются.

    Номер строки в ошибке (поле lines-2-quantity) считается по непустым
    строкам; форма после ошибки показывается без пустых строк в середине,
    поэтому номер совпадает с позицией строки на экране.
    """
    product_ids = request.form.getlist("product_id")
    quantities = request.form.getlist("quantity")
    lines = []
    for pid, qty in zip(product_ids, quantities):
        if pid.strip() or qty.strip():
            lines.append({"product_id": pid.strip(), "quantity": qty.strip()})
    return lines


def _render_doc_form(doc, doc_type, lines, comment, errors):
    rows = list(lines) + [{"product_id": "", "quantity": ""}] * (
        DOC_FORM_ROWS if not lines else 1)
    return render_template("documents/form.html", doc=doc, doc_type=doc_type,
                           rows=rows, comment=comment, errors=errors, today=services.today(),
                           products=_active_products()), (400 if errors else 200)


@bp.route("/documents/new", methods=["GET", "POST"])
def document_new():
    doc_type = request.values.get("type", "in")
    if doc_type not in DOC_TYPES:
        abort(404)
    if request.method == "GET":
        return _render_doc_form(None, doc_type, [], "", {})
    lines, comment = _lines_from_form(), request.form.get("comment", "")
    try:
        doc_id = services.create_document(get_db(), doc_type, lines, comment)
    except WarehouseError as e:
        return _render_doc_form(None, doc_type, lines, comment, {e.field or "form": e.message})
    if request.form.get("action") == "post":
        return _post_and_redirect(doc_id)
    flash("Черновик сохранён", "ok")
    return redirect(url_for("main.document_view", doc_id=doc_id))


def _load_document(doc_id):
    try:
        return services.get_document(get_db(), doc_id)
    except WarehouseError:
        abort(404)


@bp.route("/documents/<int:doc_id>")
def document_view(doc_id):
    doc = _load_document(doc_id)
    log = services.get_change_log(get_db(), "document", doc_id)
    return render_template("documents/view.html", doc=doc, log=log)


PRINT_TITLES = {"in": "Приходная накладная", "out": "Расходная накладная"}


@bp.route("/documents/<int:doc_id>/print")
def document_print(doc_id):
    """Печатная форма: отдельная страница без меню, её печатают или сохраняют в PDF."""
    doc = _load_document(doc_id)
    doc_date = date.fromisoformat(doc["doc_date"]).strftime("%d.%m.%Y")
    return render_template("documents/print.html", doc=doc, title=PRINT_TITLES[doc["doc_type"]],
                           doc_date=doc_date, printed_at=services.now_utc())


@bp.route("/documents/<int:doc_id>/edit", methods=["GET", "POST"])
def document_edit(doc_id):
    doc = _load_document(doc_id)
    if doc["status"] != "draft":
        flash("Редактировать можно только черновик", "error")
        return redirect(url_for("main.document_view", doc_id=doc_id))
    if request.method == "GET":
        lines = [{"product_id": str(l["product_id"]), "quantity": str(l["quantity"])}
                 for l in doc["lines"]]
        return _render_doc_form(doc, doc["doc_type"], lines, doc["comment"] or "", {})
    lines, comment = _lines_from_form(), request.form.get("comment", "")
    try:
        services.update_document(get_db(), doc_id, lines, comment)
    except WarehouseError as e:
        return _render_doc_form(doc, doc["doc_type"], lines, comment, {e.field or "form": e.message})
    if request.form.get("action") == "post":
        return _post_and_redirect(doc_id)
    flash("Черновик сохранён", "ok")
    return redirect(url_for("main.document_view", doc_id=doc_id))


def _post_and_redirect(doc_id):
    try:
        posted = services.post_document(get_db(), doc_id)
    except WarehouseError as e:
        flash(e.message, "error")
    else:
        flash("Документ проведён" if posted else
              "Документ уже был проведён, остатки не изменились", "ok")
    return redirect(url_for("main.document_view", doc_id=doc_id))


@bp.route("/documents/<int:doc_id>/post", methods=["POST"])
def document_post(doc_id):
    _load_document(doc_id)
    return _post_and_redirect(doc_id)


@bp.route("/documents/<int:doc_id>/copy", methods=["POST"])
def document_copy(doc_id):
    """Новый черновик текущей датой с теми же строками; открывается на правку."""
    doc = _load_document(doc_id)
    try:
        new_id, skipped = services.copy_document(get_db(), doc_id)
    except WarehouseError as e:
        flash(e.message, "error")
        return redirect(url_for("main.document_view", doc_id=doc_id))
    message = f"Создан черновик — копия {doc['number']}. Проверьте строки и проведите."
    if skipped:
        message += " Неактивные товары не скопированы: " + ", ".join(skipped) + "."
    flash(message, "ok")
    return redirect(url_for("main.document_edit", doc_id=new_id))


@bp.route("/documents/<int:doc_id>/cancel", methods=["POST"])
def document_cancel(doc_id):
    _load_document(doc_id)
    try:
        cancelled = services.cancel_document(get_db(), doc_id)
    except WarehouseError as e:
        flash(e.message, "error")
    else:
        flash("Документ отменён" if cancelled else "Документ уже был отменён", "ok")
    return redirect(url_for("main.document_view", doc_id=doc_id))


# --- остатки и CSV ------------------------------------------------------------

def _stock_filters():
    return {
        "q": request.args.get("q", "").strip(),
        "active": _choice(request.args.get("active", ""), STOCK_ACTIVE),
        "balance": _choice(request.args.get("balance", ""), STOCK_BALANCE),
    }


def _stock_rows(f):
    return services.get_stock(get_db(), search=f["q"], active=f["active"] or None,
                              balance=f["balance"] or None)


@bp.route("/stock")
def stock():
    f = _stock_filters()
    rows = _stock_rows(f)
    return render_template("stock.html", rows=rows, f=f,
                           total=sum(r["quantity"] for r in rows),
                           active_choices=STOCK_ACTIVE, balance_choices=STOCK_BALANCE,
                           filtered=any(f.values()))


FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def csv_safe(value):
    """Защита от выполнения формул в Excel/LibreOffice (CSV injection).

    Текст, который начинается с = + - @ или табуляции, табличный редактор
    может принять за формулу. Апостроф в начале заставляет считать ячейку
    текстом. Числа (остаток) не меняются.
    """
    if isinstance(value, str) and value.startswith(FORMULA_START):
        return "'" + value
    return value


@bp.route("/stock.csv")
def stock_csv():
    """Остатки в CSV с теми же фильтрами, что на экране.

    UTF-8 с BOM и разделитель «;» — так файл без настроек открывается
    в русском Excel и в LibreOffice.
    """
    f = _stock_filters()
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    writer.writerow(["Артикул", "Название", "Ед.", "Активен", "Остаток", "Минимум"])
    for r in _stock_rows(f):
        writer.writerow([csv_safe(r["sku"]), csv_safe(r["name"]), r["unit"],
                         "да" if r["is_active"] else "нет", r["quantity"],
                         r["min_stock"] or ""])
    filename = f"stock_{services.today()}.csv"
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


# --- движения товара ----------------------------------------------------------

@bp.route("/movements")
def movements():
    db = get_db()
    today = services.today()
    month_start = date.fromisoformat(today).replace(day=1).isoformat()
    f = {
        "product_id": request.args.get("product_id", "").strip(),
        "date_from": request.args.get("date_from", "").strip() or month_start,
        "date_to": request.args.get("date_to", "").strip() or today,
    }
    products = [dict(r) for r in db.execute(
        "SELECT id, sku, name, is_active FROM products ORDER BY sku")]
    errors, card, product = {}, None, None
    if f["product_id"]:
        try:
            product = services.get_product(db, int(f["product_id"]))
        except (ValueError, WarehouseError):
            errors["product_id"] = "Выберите товар из списка"
        else:
            try:
                card = services.get_movements(db, product["id"], f["date_from"],
                                              f["date_to"])
            except WarehouseError as e:
                errors[e.field or "form"] = e.message
    chart = balance_chart.build_balance_chart(card, product["min_stock"]) if card else None
    return render_template("movements.html", f=f, products=products, card=card,
                           product=product, chart=chart, max_chart_days=balance_chart.MAX_DAYS,
                           errors=errors), (400 if errors else 200)
