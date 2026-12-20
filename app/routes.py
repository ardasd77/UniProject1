"""Маршруты. Пока только заглушки экранов из ТЗ."""
from flask import Blueprint, render_template

bp = Blueprint("main", __name__)

SCREENS = {
    "products": "Товары",
    "documents": "Документы",
    "stock": "Остатки",
    "movements": "Движения товара",
}


@bp.route("/")
def index():
    return render_template("index.html", screens=SCREENS)


@bp.route("/<any(products, documents, stock, movements):screen>")
def placeholder(screen):
    return render_template("placeholder.html", title=SCREENS[screen])
