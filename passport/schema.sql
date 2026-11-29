-- Цифровой паспорт КРС: схема SQLite (пилот). Даты хранятся как ISO-текст.
-- Триггеры аудита и запрета удаления создаются в db.py по списку таблиц.

CREATE TABLE IF NOT EXISTS app_user (
  id INTEGER PRIMARY KEY, login TEXT NOT NULL UNIQUE,
  role TEXT NOT NULL CHECK (role IN ('zootech','vet','operator','manager','admin'))
);

-- Кто и по какому каналу сейчас пишет в базу (читается триггерами).
CREATE TABLE IF NOT EXISTS session_ctx (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  user_id INTEGER NOT NULL REFERENCES app_user(id),
  channel TEXT NOT NULL CHECK (channel IN ('ui','import','api')),
  batch_id INTEGER, reason TEXT
);

CREATE TABLE IF NOT EXISTS import_batch (
  id INTEGER PRIMARY KEY, file_name TEXT NOT NULL, sha256 TEXT NOT NULL,
  user_id INTEGER NOT NULL REFERENCES app_user(id),
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS import_row (
  id INTEGER PRIMARY KEY, batch_id INTEGER NOT NULL REFERENCES import_batch(id),
  sheet TEXT NOT NULL, row_no INTEGER NOT NULL, raw TEXT NOT NULL, row_hash TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending','inserted','updated','unchanged','merged','conflict','quarantine')),
  message TEXT, warnings TEXT, animal_id INTEGER,
  UNIQUE (batch_id, sheet, row_no)
);

CREATE TABLE IF NOT EXISTS ref_item (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, UNIQUE (kind, name)
);
CREATE TABLE IF NOT EXISTS ref_alias (
  kind TEXT NOT NULL, alias TEXT NOT NULL, ref_id INTEGER NOT NULL REFERENCES ref_item(id),
  PRIMARY KEY (kind, alias)
);
CREATE TABLE IF NOT EXISTS bull (
  id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, name TEXT, breed_id INTEGER REFERENCES ref_item(id),
  supplier TEXT, country TEXT
);
CREATE TABLE IF NOT EXISTS bull_alias (alias TEXT PRIMARY KEY, bull_id INTEGER NOT NULL REFERENCES bull(id));

CREATE TABLE IF NOT EXISTS animal (
  id INTEGER PRIMARY KEY,
  inj TEXT CHECK (inj IS NULL OR inj GLOB 'KZT[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]'),
  sex TEXT NOT NULL CHECK (sex IN ('F','M')),
  birth_date TEXT NOT NULL, name TEXT, breed_id INTEGER REFERENCES ref_item(id),
  origin TEXT, foreign_no TEXT, arrival_date TEXT,
  dam_id INTEGER REFERENCES animal(id), sire_bull_id INTEGER REFERENCES bull(id),
  record_state TEXT NOT NULL DEFAULT 'active'
    CHECK (record_state IN ('active','stub','suspect_duplicate','merged')),
  merged_into_id INTEGER REFERENCES animal(id),
  src_status TEXT, src_group_id INTEGER REFERENCES ref_item(id), note TEXT,
  source TEXT NOT NULL CHECK (source IN ('import','manual','derived')),
  import_row_id INTEGER REFERENCES import_row(id), version INTEGER NOT NULL DEFAULT 1, voided_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_animal_inj ON animal(inj)
  WHERE record_state IN ('active','stub') AND voided_at IS NULL;

CREATE TABLE IF NOT EXISTS animal_identifier (
  id INTEGER PRIMARY KEY, animal_id INTEGER NOT NULL REFERENCES animal(id),
  kind TEXT NOT NULL CHECK (kind IN ('INV','INJ','FOREIGN')),
  value TEXT NOT NULL, raw_value TEXT, valid_from TEXT, valid_to TEXT,
  source TEXT NOT NULL, import_row_id INTEGER REFERENCES import_row(id),
  version INTEGER NOT NULL DEFAULT 1, voided_at TEXT,
  UNIQUE (animal_id, kind, value)
);
CREATE INDEX IF NOT EXISTS ix_ident_value ON animal_identifier(kind, value);

CREATE TABLE IF NOT EXISTS insemination (
  id INTEGER PRIMARY KEY, animal_id INTEGER NOT NULL REFERENCES animal(id), date TEXT NOT NULL,
  bull_id INTEGER NOT NULL REFERENCES bull(id), sexed INTEGER NOT NULL, technician TEXT, heat_method TEXT,
  source TEXT NOT NULL, import_row_id INTEGER REFERENCES import_row(id),
  version INTEGER NOT NULL DEFAULT 1, voided_at TEXT, UNIQUE (animal_id, date)
);
CREATE TABLE IF NOT EXISTS pregnancy_check (
  id INTEGER PRIMARY KEY, insemination_id INTEGER NOT NULL REFERENCES insemination(id), date TEXT NOT NULL,
  result TEXT NOT NULL CHECK (result IN ('PREGNANT','OPEN')),
  source TEXT NOT NULL, import_row_id INTEGER REFERENCES import_row(id),
  version INTEGER NOT NULL DEFAULT 1, voided_at TEXT, UNIQUE (insemination_id, date)
);
CREATE TABLE IF NOT EXISTS calving (
  id INTEGER PRIMARY KEY, dam_id INTEGER NOT NULL REFERENCES animal(id), date TEXT NOT NULL,
  lactation_no INTEGER, ease TEXT, retained_placenta INTEGER NOT NULL DEFAULT 0, note TEXT,
  source TEXT NOT NULL, import_row_id INTEGER REFERENCES import_row(id),
  version INTEGER NOT NULL DEFAULT 1, voided_at TEXT, UNIQUE (dam_id, date)
);
CREATE TABLE IF NOT EXISTS calving_calf (
  id INTEGER PRIMARY KEY, calving_id INTEGER NOT NULL REFERENCES calving(id), seq INTEGER NOT NULL,
  calf_animal_id INTEGER REFERENCES animal(id), inv_raw TEXT, sex TEXT CHECK (sex IN ('F','M')),
  weight_kg REAL, alive INTEGER NOT NULL, lactation_no_src INTEGER,
  source TEXT NOT NULL, import_row_id INTEGER REFERENCES import_row(id),
  version INTEGER NOT NULL DEFAULT 1, voided_at TEXT, UNIQUE (calving_id, seq)
);
CREATE TABLE IF NOT EXISTS milk_test (
  id INTEGER PRIMARY KEY, animal_id INTEGER NOT NULL REFERENCES animal(id), test_date TEXT NOT NULL,
  calving_id INTEGER REFERENCES calving(id), milk_kg REAL, milk_raw TEXT,
  fat_pct REAL, protein_pct REAL, scc INTEGER, dim_src INTEGER,
  source TEXT NOT NULL, import_row_id INTEGER REFERENCES import_row(id),
  version INTEGER NOT NULL DEFAULT 1, voided_at TEXT, UNIQUE (animal_id, test_date)
);
CREATE TABLE IF NOT EXISTS health_case (
  id INTEGER PRIMARY KEY, animal_id INTEGER NOT NULL REFERENCES animal(id), date TEXT NOT NULL,
  diagnosis_id INTEGER NOT NULL REFERENCES ref_item(id), udder_quarter TEXT, raw_text TEXT NOT NULL,
  source TEXT NOT NULL, import_row_id INTEGER REFERENCES import_row(id),
  version INTEGER NOT NULL DEFAULT 1, voided_at TEXT, UNIQUE (animal_id, date, raw_text)
);
CREATE TABLE IF NOT EXISTS treatment (
  id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL REFERENCES health_case(id), drug TEXT NOT NULL,
  dose_text TEXT, route TEXT, course_days INTEGER CHECK (course_days >= 0),
  milk_hold_days INTEGER CHECK (milk_hold_days >= 0), milk_hold_until TEXT, vet TEXT,
  source TEXT NOT NULL, import_row_id INTEGER REFERENCES import_row(id),
  version INTEGER NOT NULL DEFAULT 1, voided_at TEXT, UNIQUE (case_id, drug)
);
CREATE TABLE IF NOT EXISTS vet_procedure (
  id INTEGER PRIMARY KEY, animal_id INTEGER NOT NULL REFERENCES animal(id), date TEXT NOT NULL,
  type TEXT NOT NULL, product TEXT, series TEXT,
  result TEXT NOT NULL CHECK (result IN ('NEG','POS','UNKNOWN','NA')), result_raw TEXT,
  source TEXT NOT NULL, import_row_id INTEGER REFERENCES import_row(id),
  version INTEGER NOT NULL DEFAULT 1, voided_at TEXT, UNIQUE (animal_id, date, type)
);
CREATE TABLE IF NOT EXISTS movement (
  id INTEGER PRIMARY KEY, animal_id INTEGER NOT NULL REFERENCES animal(id), date TEXT NOT NULL,
  from_group_id INTEGER REFERENCES ref_item(id), to_group_id INTEGER REFERENCES ref_item(id), reason TEXT,
  kind TEXT NOT NULL CHECK (kind IN ('entry','transfer','hospital_in','hospital_out')),
  source TEXT NOT NULL, import_row_id INTEGER REFERENCES import_row(id),
  version INTEGER NOT NULL DEFAULT 1, voided_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_movement ON movement
  (animal_id, date, coalesce(from_group_id, 0), coalesce(to_group_id, 0));
CREATE TABLE IF NOT EXISTS disposal (
  id INTEGER PRIMARY KEY, animal_id INTEGER NOT NULL REFERENCES animal(id), date TEXT NOT NULL,
  type TEXT NOT NULL, reason TEXT, live_weight_kg REAL, act_no TEXT NOT NULL UNIQUE,
  source TEXT NOT NULL, import_row_id INTEGER REFERENCES import_row(id),
  version INTEGER NOT NULL DEFAULT 1, voided_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_disposal_animal ON disposal(animal_id) WHERE voided_at IS NULL;

CREATE INDEX IF NOT EXISTS ix_calving_calf_animal ON calving_calf(calf_animal_id);
CREATE INDEX IF NOT EXISTS ix_health_animal ON health_case(animal_id);

CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY, occurred_at TEXT NOT NULL DEFAULT (datetime('now')),
  user_id INTEGER NOT NULL, role TEXT NOT NULL, entity TEXT NOT NULL, entity_id INTEGER NOT NULL,
  action TEXT NOT NULL, old_values TEXT, new_values TEXT, reason TEXT,
  channel TEXT NOT NULL, import_batch_id INTEGER
);
CREATE INDEX IF NOT EXISTS ix_audit ON audit_log(entity, entity_id);

CREATE TABLE IF NOT EXISTS dq_issue (
  id INTEGER PRIMARY KEY, rule TEXT NOT NULL,
  severity TEXT NOT NULL CHECK (severity IN ('critical','conflict','gap','info')),
  animal_id INTEGER REFERENCES animal(id), ref TEXT NOT NULL, message TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','resolved','waived')),
  resolution TEXT, resolved_by INTEGER REFERENCES app_user(id),
  first_seen TEXT NOT NULL DEFAULT (datetime('now')), UNIQUE (rule, ref)
);
CREATE INDEX IF NOT EXISTS ix_issue_animal ON dq_issue(animal_id, status);

-- Текущая группа: последнее обычное перемещение; незакрытый госпиталь перекрывает его.
CREATE VIEW IF NOT EXISTS v_current_group AS
SELECT a.id AS animal_id,
  CASE WHEN (SELECT m.kind FROM movement m WHERE m.animal_id = a.id AND m.voided_at IS NULL
               AND m.kind IN ('hospital_in','hospital_out') ORDER BY m.date DESC, m.id DESC LIMIT 1) = 'hospital_in'
       THEN (SELECT id FROM ref_item WHERE kind = 'group' AND name = 'Госпиталь')
       ELSE (SELECT m.to_group_id FROM movement m WHERE m.animal_id = a.id AND m.voided_at IS NULL
               AND m.kind IN ('entry','transfer') ORDER BY m.date DESC, m.id DESC LIMIT 1)
  END AS group_id
FROM animal a;

CREATE VIEW IF NOT EXISTS v_passport AS
SELECT a.id AS animal_id, a.inj,
  (SELECT value FROM animal_identifier i WHERE i.animal_id = a.id AND i.kind = 'INV' ORDER BY i.id DESC LIMIT 1) AS inv,
  a.name, a.sex, a.birth_date, b.name AS breed, a.origin, a.record_state,
  a.dam_id, s.code AS sire_code, s.name AS sire_name,
  CASE WHEN d.id IS NULL THEN 'в стаде' ELSE 'выбыло' END AS status,
  d.date AS disposal_date, d.type AS disposal_type,
  CASE WHEN d.id IS NULL THEN g.name END AS current_group,
  (SELECT max(lactation_no) FROM calving c WHERE c.dam_id = a.id) AS lactation_no,
  (SELECT max(date) FROM calving c WHERE c.dam_id = a.id) AS last_calving,
  EXISTS (SELECT 1 FROM dq_issue q WHERE q.animal_id = a.id AND q.status = 'open' AND q.severity = 'critical') AS has_critical,
  CASE
    WHEN EXISTS (SELECT 1 FROM dq_issue q WHERE q.animal_id = a.id AND q.status = 'open' AND q.severity = 'conflict') THEN 'Требует разбора'
    WHEN EXISTS (SELECT 1 FROM dq_issue q WHERE q.animal_id = a.id AND q.status = 'open' AND q.severity = 'gap') THEN 'Неполный'
    ELSE 'Полный' END AS completeness
FROM animal a
LEFT JOIN ref_item b ON b.id = a.breed_id
LEFT JOIN bull s ON s.id = a.sire_bull_id
LEFT JOIN disposal d ON d.animal_id = a.id AND d.voided_at IS NULL
LEFT JOIN v_current_group cg ON cg.animal_id = a.id
LEFT JOIN ref_item g ON g.id = cg.group_id
WHERE a.voided_at IS NULL AND a.record_state <> 'merged';

CREATE VIEW IF NOT EXISTS v_lactation AS
SELECT c.dam_id AS animal_id, c.id AS calving_id, c.lactation_no, c.date AS start_date,
  (SELECT min(n.date) FROM calving n WHERE n.dam_id = c.dam_id AND n.date > c.date) AS next_calving,
  (SELECT min(m.date) FROM movement m JOIN ref_item g ON g.id = m.to_group_id
     WHERE m.animal_id = c.dam_id AND g.name = 'Сухостой' AND m.date > c.date
       AND m.date < coalesce((SELECT min(n.date) FROM calving n WHERE n.dam_id = c.dam_id AND n.date > c.date), '9999')) AS dry_off_date,
  (SELECT count(*) FROM milk_test t WHERE t.calving_id = c.id) AS tests,
  (SELECT round(avg(milk_kg), 1) FROM milk_test t WHERE t.calving_id = c.id) AS avg_milk_kg
FROM calving c WHERE c.voided_at IS NULL;

CREATE VIEW IF NOT EXISTS v_timeline AS
SELECT animal_id, date, 'Осеменение' AS event, (SELECT code || ' ' || name FROM bull WHERE id = bull_id) AS details FROM insemination
UNION ALL SELECT i.animal_id, p.date, 'УЗИ', CASE p.result WHEN 'PREGNANT' THEN 'стельная' ELSE 'яловая' END
  FROM pregnancy_check p JOIN insemination i ON i.id = p.insemination_id
UNION ALL SELECT dam_id, date, 'Отёл', 'лактация ' || coalesce(lactation_no, '?') || ', ' || coalesce(ease, '') FROM calving
UNION ALL SELECT animal_id, test_date, 'Контрольная дойка', coalesce(milk_kg || ' кг', 'удой не определён') FROM milk_test
UNION ALL SELECT h.animal_id, h.date, 'Болезнь', h.raw_text || ' — ' || coalesce(t.drug, '') FROM health_case h LEFT JOIN treatment t ON t.case_id = h.id
UNION ALL SELECT animal_id, date, 'Ветмероприятие', type || CASE result WHEN 'POS' THEN ': ПОЛОЖИТЕЛЬНО' WHEN 'NEG' THEN ': отр.' WHEN 'UNKNOWN' THEN ': результат не определён' ELSE '' END FROM vet_procedure
UNION ALL SELECT m.animal_id, m.date, 'Перемещение', coalesce(f.name, '—') || ' → ' || coalesce(t.name, '—')
  FROM movement m LEFT JOIN ref_item f ON f.id = m.from_group_id LEFT JOIN ref_item t ON t.id = m.to_group_id
UNION ALL SELECT animal_id, date, 'Выбытие', type || ': ' || coalesce(reason, '') FROM disposal;
