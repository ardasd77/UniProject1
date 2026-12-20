-- Схема БД «Склад» (ТЗ №22). SQLite >= 3.37 (STRICT-таблицы).
-- У каждой сущности внутренний ID; связи хранятся только по ID.
-- Время событий хранится в UTC с явным смещением (+00:00),
-- даты без времени — в формате ISO YYYY-MM-DD.

PRAGMA foreign_keys = ON;

-- Товары
CREATE TABLE IF NOT EXISTS products (
    id          INTEGER PRIMARY KEY,
    sku         TEXT    NOT NULL UNIQUE CHECK (length(trim(sku)) > 0),   -- артикул
    name        TEXT    NOT NULL CHECK (length(trim(name)) > 0),
    unit        TEXT    NOT NULL DEFAULT 'шт' CHECK (unit = 'шт'),
    is_active   INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    min_stock   INTEGER NOT NULL DEFAULT 0 CHECK (min_stock >= 0),           -- порог «мало», 0 = не следить
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'))
) STRICT;

CREATE INDEX IF NOT EXISTS idx_products_name ON products (name);

-- Складские документы (шапка)
CREATE TABLE IF NOT EXISTS documents (
    id           INTEGER PRIMARY KEY,
    number       TEXT    NOT NULL UNIQUE CHECK (length(trim(number)) > 0),
    doc_date     TEXT    NOT NULL
                 CHECK (doc_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
                        AND date(doc_date) = doc_date),
    doc_type     TEXT    NOT NULL CHECK (doc_type IN ('in', 'out')),            -- приход / расход
    status       TEXT    NOT NULL DEFAULT 'draft'
                 CHECK (status IN ('draft', 'posted', 'cancelled')),           -- черновик / проведён / отменён
    comment      TEXT,
    created_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')),
    posted_at    TEXT,
    cancelled_at TEXT
) STRICT;

CREATE INDEX IF NOT EXISTS idx_documents_date ON documents (doc_date);
CREATE INDEX IF NOT EXISTS idx_documents_status ON documents (status);

-- Строки документов
CREATE TABLE IF NOT EXISTS document_lines (
    id           INTEGER PRIMARY KEY,
    document_id  INTEGER NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    product_id   INTEGER NOT NULL REFERENCES products (id) ON DELETE RESTRICT,
    quantity     INTEGER NOT NULL CHECK (quantity > 0),
    UNIQUE (document_id, product_id)          -- один товар — одна строка в документе
) STRICT;

CREATE INDEX IF NOT EXISTS idx_lines_product ON document_lines (product_id);

-- Журнал изменений
CREATE TABLE IF NOT EXISTS change_log (
    id          INTEGER PRIMARY KEY,
    changed_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')),
    entity      TEXT    NOT NULL CHECK (entity IN ('product', 'document')),
    entity_id   INTEGER NOT NULL,
    action      TEXT    NOT NULL,   -- create / update / post / cancel / delete
    details     TEXT                -- JSON с изменёнными полями
) STRICT;

CREATE INDEX IF NOT EXISTS idx_change_log_entity ON change_log (entity, entity_id);

-- Остатки: приходы − расходы по проведённым документам.
-- Остатки не хранятся отдельно, а считаются, поэтому повторное
-- проведение не может задвоить движение.
CREATE VIEW IF NOT EXISTS stock_balances AS
SELECT p.id AS product_id,
       COALESCE(SUM(m.qty), 0) AS quantity
FROM products p
LEFT JOIN (
    SELECT l.product_id,
           CASE d.doc_type WHEN 'in' THEN l.quantity ELSE -l.quantity END AS qty
    FROM document_lines l
    JOIN documents d ON d.id = l.document_id
    WHERE d.status = 'posted'
) m ON m.product_id = p.id
GROUP BY p.id;
