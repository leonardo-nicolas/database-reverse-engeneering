-- Dados inventados para exercitar o catálogo e as exportações SQLite.
CREATE TABLE category (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE item (
    id INTEGER PRIMARY KEY,
    category_id INTEGER NOT NULL REFERENCES category (id),
    label TEXT NOT NULL
);
CREATE INDEX item_by_category ON item (category_id);
CREATE VIEW item_catalog AS
SELECT item.id, item.label, category.name AS category
FROM item JOIN category ON item.category_id = category.id;
CREATE TRIGGER item_label_required BEFORE INSERT ON item
WHEN length(trim(NEW.label)) = 0
BEGIN
    SELECT RAISE(ABORT, 'Informe um rótulo');
END;
INSERT INTO category VALUES (1, 'Exemplo');
INSERT INTO item VALUES (1, 1, 'Amostra');
