"""График остатка товара по дням для экрана «Движения товара».

Геометрия считается здесь, на сервере, а шаблон только рисует SVG.
Так график виден и без JavaScript; скрипт на странице добавляет лишь
подсказку при наведении.
"""
from datetime import date, timedelta

MAX_DAYS = 366                 # за более длинный период график не строится

WIDTH, HEIGHT = 720, 240
LEFT, RIGHT, TOP, BOTTOM = 48, 16, 16, 32


def daily_balances(card):
    """Остаток на конец каждого дня периода по карточке get_movements().

    Возвращает список dict: date, balance, qty_in, qty_out (за день).
    """
    start = date.fromisoformat(card["date_from"])
    end = date.fromisoformat(card["date_to"])
    by_day = {}
    for r in card["rows"]:
        day = by_day.setdefault(r["doc_date"], [0, 0])
        day[0] += r["qty_in"]
        day[1] += r["qty_out"]
    result, balance, current = [], card["opening"], start
    while current <= end:
        key = current.isoformat()
        qty_in, qty_out = by_day.get(key, (0, 0))
        balance += qty_in - qty_out
        result.append({"date": key, "balance": balance,
                       "qty_in": qty_in, "qty_out": qty_out})
        current += timedelta(days=1)
    return result


def _nice_step(top, ticks=4):
    """Шаг делений оси: 1, 2 или 5 × 10^k, чтобы делений было около ticks."""
    raw = max(top / ticks, 1)
    power = 1
    while power * 10 <= raw:
        power *= 10
    for mult in (1, 2, 5, 10):
        if mult * power >= raw:
            return mult * power
    return 10 * power


def _short(iso):
    return f"{iso[8:10]}.{iso[5:7]}"


def build_balance_chart(card, min_stock=0):
    """Данные для SVG: ступенчатая линия остатка, оси, линия минимума.

    Возвращает None, если период длиннее MAX_DAYS.
    """
    days = daily_balances(card) if card else []
    if not days or len(days) > MAX_DAYS:
        return None
    plot_w, plot_h = WIDTH - LEFT - RIGHT, HEIGHT - TOP - BOTTOM
    peak = max([d["balance"] for d in days] + [min_stock, 1])
    step = _nice_step(peak)
    y_max = -(-peak // step) * step          # округление вверх до деления
    if y_max == min_stock:                    # линия минимума не сливается с рамкой
        y_max += step

    def y(value):
        return round(TOP + plot_h * (1 - value / y_max), 1)

    n = len(days)
    col = plot_w / n                          # каждый день — колонка одинаковой ширины
    for i, d in enumerate(days):
        d["x0"] = round(LEFT + i * col, 1)
        d["x1"] = round(LEFT + (i + 1) * col, 1)
        d["cx"] = round(LEFT + (i + 0.5) * col, 1)
        d["y"] = y(d["balance"])
        d["moved"] = bool(d["qty_in"] or d["qty_out"])
        d["label"] = _short(d["date"])

    # ступенька: остаток держится весь день, меняется на границе дней
    path = [f"M{days[0]['x0']},{y(card['opening'])}", f"V{days[0]['y']}"]
    for i, d in enumerate(days):
        if i:
            path.append(f"V{d['y']}")
        path.append(f"H{d['x1']}")

    label_every = max(1, -(-n // 7))          # не больше 7 подписей дат
    x_ticks = [d for i, d in enumerate(days) if i % label_every == 0]

    return {
        "width": WIDTH, "height": HEIGHT, "left": LEFT, "right": WIDTH - RIGHT,
        "top": TOP, "bottom": HEIGHT - BOTTOM,
        "path": " ".join(path), "days": days, "x_ticks": x_ticks,
        "y_ticks": [{"value": v, "y": y(v)} for v in range(0, y_max + 1, step)],
        "min_stock": min_stock, "min_y": y(min_stock) if min_stock else None,
        "dense": col < 10,                    # узкие колонки — без точек
    }
