"""Экраны, поиск, CSV-экспорт, CSRF и демо-данные."""
import csv
import io
import re

import pytest

from app import create_app, demo, services
from app.db import get_db, init_db


def add_product(db, sku, name, active=True):
    return services.create_product(db, sku, name, active)


def receipt(db, *lines):
    doc = services.create_document(
        db, "in", [{"product_id": p, "quantity": q} for p, q in lines])
    services.post_document(db, doc)
    return doc


def read_csv(resp):
    text = resp.get_data(as_text=True)
    assert text.startswith("\ufeff")
    return list(csv.reader(io.StringIO(text[1:]), delimiter=";"))


@pytest.fixture
def stocked(db):
    a = add_product(db, "A-1", "Болт М8")
    b = add_product(db, "B-2", "Гайка М8")
    z = add_product(db, "Z-9", "Шайба")
    receipt(db, (a, 10), (b, 4))
    return a, b, z


# --- страницы и пустые состояния ---------------------------------------------

@pytest.mark.parametrize("url,text", [
    ("/products", "Товаров пока нет"),
    ("/documents", "Документов пока нет"),
    ("/stock", "Товаров пока нет"),
    ("/movements", "Товаров пока нет"),
])
def test_empty_states(client, url, text):
    resp = client.get(url)
    assert resp.status_code == 200
    assert text in resp.get_data(as_text=True)


def test_all_screens_with_data(client, stocked):
    a = stocked[0]
    for url in ["/", "/products", "/documents", "/stock", "/documents/1",
                f"/movements?product_id={a}", "/products/new", f"/products/{a}/edit",
                "/documents/new?type=in", "/documents/new?type=out"]:
        assert client.get(url).status_code == 200, url


def test_unknown_records_give_404(client):
    for url in ["/documents/99", "/products/99/edit", "/products/99/delete",
                "/documents/new?type=move"]:
        assert client.get(url).status_code == 404, url


def test_user_html_is_escaped(client, db):
    add_product(db, "X-1", "<script>alert(1)</script>")
    html = client.get("/products").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


# --- поиск товаров ------------------------------------------------------------

def test_search_by_name_ignores_case_in_cyrillic(client, stocked):
    html = client.get("/products?q=БОЛТ").get_data(as_text=True)
    assert "A-1" in html and "B-2" not in html


def test_search_by_sku(client, stocked):
    html = client.get("/products?q=b-2").get_data(as_text=True)
    assert "B-2" in html and "A-1" not in html


def test_search_percent_is_literal(client, stocked):
    html = client.get("/products?q=%25").get_data(as_text=True)
    assert "Ничего не найдено" in html


# --- товары: формы и удаление ------------------------------------------------

def test_create_product_shows_field_errors(client, stocked):
    resp = client.post("/products/new", data={"sku": "A-1", "name": " "})
    html = resp.get_data(as_text=True)
    assert resp.status_code == 400
    assert "Товар с артикулом A-1 уже есть" in html
    assert "Укажите название" in html
    assert 'aria-invalid="true"' in html


def test_create_and_edit_product(client, db):
    resp = client.post("/products/new", data={"sku": "N-1", "name": "Новый", "is_active": "1"})
    assert resp.status_code == 302
    pid = db.execute("SELECT id FROM products WHERE sku = 'N-1'").fetchone()[0]
    client.post(f"/products/{pid}/edit", data={"sku": "N-1", "name": "Новый 2"})
    row = db.execute("SELECT name, is_active FROM products WHERE id = ?", (pid,)).fetchone()
    assert tuple(row) == ("Новый 2", 0)
    actions = [e["action"] for e in services.get_change_log(db, "product", pid)]
    assert actions == ["update", "create"]


def test_delete_needs_confirmation_page(client, db):
    pid = add_product(db, "D-1", "Удаляемый")
    resp = client.get(f"/products/{pid}/delete")
    assert "Да, удалить" in resp.get_data(as_text=True)
    assert db.execute("SELECT 1 FROM products WHERE id = ?", (pid,)).fetchone()
    client.post(f"/products/{pid}/delete")
    assert db.execute("SELECT 1 FROM products WHERE id = ?", (pid,)).fetchone() is None


def test_product_with_movements_cannot_be_deleted(client, db, stocked):
    a = stocked[0]
    assert "удалить его нельзя" in client.get(f"/products/{a}/delete").get_data(as_text=True)
    resp = client.post(f"/products/{a}/delete", follow_redirects=True)
    assert "удалить его нельзя" in resp.get_data(as_text=True)
    assert db.execute("SELECT 1 FROM products WHERE id = ?", (a,)).fetchone()


# --- документы ----------------------------------------------------------------

def test_create_and_post_document_from_form(client, db, stocked):
    a, b, _ = stocked
    resp = client.post("/documents/new", data={
        "type": "out", "product_id": [str(a), "", str(b)], "quantity": ["3", "", "1"],
        "comment": "тест", "action": "post"}, follow_redirects=True)
    assert "Документ проведён" in resp.get_data(as_text=True)
    assert services.get_balance(db, a) == 7
    assert services.get_balance(db, b) == 3


def test_document_form_line_error_next_to_field(client, db, stocked):
    a = stocked[0]
    resp = client.post("/documents/new", data={
        "type": "in", "product_id": [str(a), str(a)], "quantity": ["1", "x"]})
    html = resp.get_data(as_text=True)
    assert resp.status_code == 400
    assert 'id="lines-2-quantity-error"' in html
    assert db.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 1


def test_post_shortage_shows_message_and_keeps_stock(client, db, stocked):
    a, b, _ = stocked
    doc = services.create_document(db, "out", [{"product_id": a, "quantity": 2},
                                               {"product_id": b, "quantity": 8}])
    resp = client.post(f"/documents/{doc}/post", follow_redirects=True)
    assert "не хватает остатка" in resp.get_data(as_text=True)
    assert services.get_balance(db, a) == 10


def test_repeat_post_and_cancel(client, db, stocked):
    resp = client.post("/documents/1/post", follow_redirects=True)
    assert "уже был проведён" in resp.get_data(as_text=True)
    client.post("/documents/1/cancel")
    assert services.get_document(db, 1)["status"] == "cancelled"
    assert client.get("/documents/1/edit").status_code == 302


# --- остатки и CSV ------------------------------------------------------------

def test_stock_filters(client, stocked):
    html = client.get("/stock?balance=zero").get_data(as_text=True)
    assert "Z-9" in html and "A-1" not in html


def test_csv_matches_filters(client, stocked):
    rows = read_csv(client.get("/stock.csv?balance=positive&q=м8"))
    assert rows[0] == ["Артикул", "Название", "Ед.", "Активен", "Остаток", "Минимум"]
    assert rows[1:] == [["A-1", "Болт М8", "шт", "да", "10", ""],
                        ["B-2", "Гайка М8", "шт", "да", "4", ""]]


def test_csv_inactive_filter(client, db, stocked):
    services.update_product(db, stocked[2], "Z-9", "Шайба", False)
    rows = read_csv(client.get("/stock.csv?active=inactive"))
    assert [r[0] for r in rows[1:]] == ["Z-9"]


def test_csv_link_keeps_filters(client, stocked):
    html = client.get("/stock?q=bolt&balance=zero").get_data(as_text=True)
    link = re.search(r'href="(/stock\.csv[^"]*)"', html).group(1)
    assert "q=bolt" in link and "balance=zero" in link


@pytest.mark.parametrize("name", ["=HYPERLINK(\"x\")", "+1", "-2+3", "@SUM(A1)"])
def test_csv_formula_injection_protected(client, db, name):
    add_product(db, "=1+1", name)
    rows = read_csv(client.get("/stock.csv"))
    assert rows[1][:2] == ["'=1+1", "'" + name]


def test_csv_safe_leaves_plain_values():
    from app.routes import csv_safe
    assert csv_safe("Болт") == "Болт"
    assert csv_safe(5) == 5
    assert csv_safe("\tX") == "'\tX"


# --- движения -----------------------------------------------------------------

def test_movements_card(client, stocked):
    a = stocked[0]
    today = services.today()
    html = client.get(f"/movements?product_id={a}&date_from={today}&date_to={today}") \
        .get_data(as_text=True)
    assert "Остаток на начало" in html and "П-0001" in html


def test_movements_field_errors(client, stocked):
    a = stocked[0]
    resp = client.get(f"/movements?product_id={a}&date_from=2026-13-01&date_to=2026-12-01")
    assert resp.status_code == 400
    assert 'id="date_from-error"' in resp.get_data(as_text=True)
    resp = client.get("/movements?product_id=abc")
    assert 'id="product_id-error"' in resp.get_data(as_text=True)


# --- CSRF ---------------------------------------------------------------------

@pytest.fixture
def csrf_client(tmp_path):
    app = create_app({"TESTING": True, "DATABASE": str(tmp_path / "csrf.sqlite3")})
    with app.app_context():
        init_db()
    return app, app.test_client()


def test_post_without_csrf_token_is_rejected(csrf_client):
    app, client = csrf_client
    resp = client.post("/products/new", data={"sku": "C-1", "name": "Без токена"})
    assert resp.status_code == 400
    assert "Форма устарела" in resp.get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM products").fetchone()[0] == 0


def test_post_with_csrf_token_works(csrf_client):
    app, client = csrf_client
    html = client.get("/products/new").get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
    resp = client.post("/products/new", data={"sku": "C-1", "name": "С токеном",
                                              "csrf_token": token})
    assert resp.status_code == 302


# --- демо-данные --------------------------------------------------------------

def test_demo_data_counts_and_idempotency(db):
    assert demo.load_demo(db) == (15, 16)
    assert demo.load_demo(db) == (0, 0)
    count = lambda sql: db.execute(sql).fetchone()[0]
    assert count("SELECT COUNT(*) FROM products") == 15
    assert count("SELECT COUNT(*) FROM documents WHERE doc_type='in' AND status='posted'") == 8
    assert count("SELECT COUNT(*) FROM documents WHERE doc_type='out' AND status='posted'") == 8
    assert count("SELECT COUNT(*) FROM stock_balances WHERE quantity < 0") == 0
    zero = db.execute("SELECT p.sku FROM stock_balances s JOIN products p "
                      "ON p.id = s.product_id WHERE s.quantity = 0").fetchall()
    assert [r[0] for r in zero] == ["DEMO-015"]


def test_demo_keeps_user_data(db, stocked):
    demo.load_demo(db)
    assert services.get_balance(db, stocked[0]) == 10
    assert db.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 18


def test_demo_cli(app):
    runner = app.test_cli_runner()
    assert "товаров 15, документов 16" in runner.invoke(args=["load-demo"]).output
    assert "уже загружены" in runner.invoke(args=["load-demo"]).output


@pytest.mark.parametrize("url", ["/", "/products", "/documents", "/stock"])
def test_easter_egg_hint_and_script_on_every_page(client, url):
    html = client.get(url).get_data(as_text=True)
    assert "↑↑↓↓←→←→BA" in html
    assert "easter.js" in html
    assert client.get("/static/easter.js").status_code == 200


def test_favicon(client):
    html = client.get("/").get_data(as_text=True)
    assert 'rel="icon"' in html and "icons/favicon.svg" in html
    for name in ("favicon.ico", "favicon.svg", "apple-touch-icon.png"):
        assert client.get(f"/static/icons/{name}").status_code == 200
