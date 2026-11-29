"""Миграции схемы. Номер версии хранится в PRAGMA user_version.

schema.sql задаёт базовую (версия 0) схему; всё новое добавляется отдельным шагом,
поэтому база, созданная прежней версией кода, обновляется без потери данных.
"""


def _v1(con):
    """Аудит по животным, партии импорта, настройки, решения по разбору."""
    triggers = [r[0] for r in con.execute("""SELECT name FROM sqlite_master WHERE type = 'trigger'
        AND (name LIKE 'audit_%' OR name LIKE 'reason_%' OR name LIKE 'nodelete_%')""")]
    for name in triggers:  # будут пересозданы в новом виде
        con.execute(f'DROP TRIGGER {name}')
    for sql in (
        """ALTER TABLE import_batch ADD COLUMN status TEXT NOT NULL DEFAULT 'committed'
             CHECK (status IN ('committed','rolled_back'))""",
        'ALTER TABLE import_batch ADD COLUMN rolled_back_at TEXT',
        'ALTER TABLE import_batch ADD COLUMN rolled_back_by INTEGER REFERENCES app_user(id)',
        'ALTER TABLE import_batch ADD COLUMN rollback_reason TEXT',
        'ALTER TABLE audit_log ADD COLUMN animal_id INTEGER',
        'DROP TABLE session_ctx',
        """CREATE TABLE session_ctx (
             id INTEGER PRIMARY KEY CHECK (id = 1), user_id INTEGER NOT NULL REFERENCES app_user(id),
             channel TEXT NOT NULL CHECK (channel IN ('ui','import','api','recalc','rollback')),
             batch_id INTEGER, reason TEXT)""",
        """CREATE TABLE setting (
             id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, value TEXT NOT NULL,
             confirmed INTEGER NOT NULL DEFAULT 0, version INTEGER NOT NULL DEFAULT 1)""",
        """CREATE TABLE decision (
             id INTEGER PRIMARY KEY, target_type TEXT NOT NULL CHECK (target_type IN ('quarantine','issue','card')),
             target_key TEXT NOT NULL, action TEXT NOT NULL, animal_id INTEGER, animal_ref TEXT,
             comment TEXT NOT NULL CHECK (trim(comment) <> ''), user_id INTEGER NOT NULL REFERENCES app_user(id),
             created_at TEXT NOT NULL DEFAULT (datetime('now')))""",
        'CREATE INDEX ix_decision ON decision(target_type, target_key)',
        'CREATE INDEX ix_import_row_hash ON import_row(sheet, row_hash)',
        'CREATE INDEX ix_import_row_status ON import_row(status)',
        'CREATE INDEX ix_audit_animal ON audit_log(animal_id)',
        'CREATE INDEX ix_audit_batch ON audit_log(import_batch_id)',
    ):
        con.execute(sql)
    # заполнить animal_id в уже накопленном журнале
    of = {'animal': 'entity_id',
          'calving': "json_extract(new_values, '$.dam_id')",
          'pregnancy_check': "(SELECT animal_id FROM insemination WHERE id = json_extract(new_values, '$.insemination_id'))",
          'calving_calf': "(SELECT dam_id FROM calving WHERE id = json_extract(new_values, '$.calving_id'))",
          'treatment': "(SELECT animal_id FROM health_case WHERE id = json_extract(new_values, '$.case_id'))"}
    frozen = con.execute("SELECT sql FROM sqlite_master WHERE name = 'audit_frozen_update'").fetchone()
    if frozen:
        con.execute('DROP TRIGGER audit_frozen_update')  # вернёт db._create_triggers
    for entity, expr in of.items():
        con.execute(f'UPDATE audit_log SET animal_id = {expr} WHERE entity = ?', (entity,))
    marks = ','.join('?' * len(of))
    con.execute(f"""UPDATE audit_log SET animal_id = json_extract(new_values, '$.animal_id')
        WHERE entity NOT IN ({marks})""", list(of))
    # Карантин: последняя загрузка каждой строки среди неоткатанных партий, ещё не привязанная вручную.
    con.execute("""CREATE VIEW v_quarantine AS
        SELECT r.* FROM import_row r JOIN import_batch b ON b.id = r.batch_id
        WHERE r.status IN ('quarantine','conflict') AND b.status = 'committed'
          AND NOT EXISTS (SELECT 1 FROM import_row n JOIN import_batch nb ON nb.id = n.batch_id
                          WHERE n.sheet = r.sheet AND n.row_hash = r.row_hash AND n.id > r.id AND nb.status = 'committed')
          AND coalesce((SELECT d.action FROM decision d WHERE d.target_type = 'quarantine'
                        AND d.target_key = r.sheet || ':' || r.row_hash ORDER BY d.id DESC LIMIT 1), '') <> 'link'""")


def _v2(con):
    """Учётные записи и сессии, сторнирование записей, ФИО в журнале."""
    triggers = [r[0] for r in con.execute("""SELECT name FROM sqlite_master WHERE type = 'trigger'
        AND (name LIKE 'audit_%' OR name LIKE 'reason_%' OR name LIKE 'nodelete_%')""")]
    for name in triggers:  # вернёт db._create_triggers
        con.execute(f'DROP TRIGGER {name}')
    for sql in (
        'ALTER TABLE app_user ADD COLUMN full_name TEXT',
        'ALTER TABLE app_user ADD COLUMN password_hash TEXT',
        'ALTER TABLE app_user ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1',
        'ALTER TABLE app_user ADD COLUMN is_demo INTEGER NOT NULL DEFAULT 0',
        'ALTER TABLE app_user ADD COLUMN created_at TEXT',
        """CREATE TABLE user_group (
             user_id INTEGER NOT NULL REFERENCES app_user(id), group_name TEXT NOT NULL,
             PRIMARY KEY (user_id, group_name))""",
        """CREATE TABLE session (
             id INTEGER PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE,
             user_id INTEGER NOT NULL REFERENCES app_user(id), created_at TEXT NOT NULL,
             expires_at TEXT NOT NULL, last_seen TEXT NOT NULL, revoked_at TEXT)""",
        """CREATE TABLE auth_event (
             id INTEGER PRIMARY KEY, occurred_at TEXT NOT NULL DEFAULT (datetime('now')),
             login TEXT NOT NULL, user_id INTEGER, event TEXT NOT NULL,
             by_user_id INTEGER, details TEXT)""",
        'CREATE INDEX ix_auth_event ON auth_event(login, id)',
        'ALTER TABLE audit_log ADD COLUMN user_name TEXT',
        'DROP TABLE session_ctx',
        """CREATE TABLE session_ctx (
             id INTEGER PRIMARY KEY CHECK (id = 1), user_id INTEGER NOT NULL REFERENCES app_user(id),
             channel TEXT NOT NULL CHECK (channel IN ('ui','import','api','recalc','rollback','reversal')),
             batch_id INTEGER, reason TEXT)""",
        # сторнированная запись: полный снимок убранных строк, кто, когда и почему
        """CREATE TABLE reversal (
             id INTEGER PRIMARY KEY, record_type TEXT NOT NULL, record_id INTEGER NOT NULL, animal_id INTEGER,
             reason TEXT NOT NULL CHECK (trim(reason) <> ''), user_id INTEGER NOT NULL REFERENCES app_user(id),
             created_at TEXT NOT NULL DEFAULT (datetime('now')), snapshot TEXT NOT NULL)""",
        'CREATE INDEX ix_reversal_animal ON reversal(animal_id)',
        # натуральные ключи, которые импорт не должен создавать заново (отменены или исправлены вручную)
        """CREATE TABLE blocked_key (
             table_name TEXT NOT NULL, key TEXT NOT NULL, reason TEXT NOT NULL,
             user_id INTEGER NOT NULL REFERENCES app_user(id),
             created_at TEXT NOT NULL DEFAULT (datetime('now')), PRIMARY KEY (table_name, key))""",
    ):
        con.execute(sql)
    for table in ('auth_event', 'reversal'):
        for event in ('UPDATE', 'DELETE'):
            con.execute(f"""CREATE TRIGGER frozen_{table}_{event.lower()} BEFORE {event} ON {table}
                BEGIN SELECT RAISE(ABORT, 'журнал изменений неизменяем'); END""")
    if con.execute("SELECT 1 FROM sqlite_master WHERE name = 'audit_frozen_update'").fetchone():
        con.execute('DROP TRIGGER audit_frozen_update')  # вернёт db._create_triggers
    con.execute('UPDATE audit_log SET user_name = (SELECT login FROM app_user u WHERE u.id = audit_log.user_id)')


def _v3(con):
    """Закрытие случаев лечения и быстрое внесение."""
    # триггеры журнала перечисляют колонки таблицы: пересоздать после добавления новых
    for table in ('health_case', 'treatment'):
        for event in ('insert', 'update', 'delete'):
            con.execute(f'DROP TRIGGER IF EXISTS audit_{table}_{event}')
    for sql in (
        'ALTER TABLE health_case ADD COLUMN recovered_on TEXT',
        'ALTER TABLE health_case ADD COLUMN recovery_note TEXT',
        'ALTER TABLE treatment ADD COLUMN comment TEXT',
        # конец ожидания, назначенный ветврачом вместо расчётного
        'ALTER TABLE treatment ADD COLUMN hold_override TEXT',
        """CREATE TABLE fast_entry (
             id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES app_user(id), request_id TEXT NOT NULL,
             animal_id INTEGER NOT NULL, scenario TEXT NOT NULL, record_type TEXT NOT NULL,
             record_id INTEGER NOT NULL, audit_id INTEGER NOT NULL, summary TEXT NOT NULL,
             created_at TEXT NOT NULL DEFAULT (datetime('now')), UNIQUE (user_id, request_id))""",
        'DROP VIEW v_timeline',
        """CREATE VIEW v_timeline AS
SELECT animal_id, date, 'Осеменение' AS event, (SELECT code || ' ' || name FROM bull WHERE id = bull_id) AS details FROM insemination
UNION ALL SELECT i.animal_id, p.date, 'УЗИ', CASE p.result WHEN 'PREGNANT' THEN 'стельная' ELSE 'яловая' END
  FROM pregnancy_check p JOIN insemination i ON i.id = p.insemination_id
UNION ALL SELECT dam_id, date, 'Отёл', 'лактация ' || coalesce(lactation_no, '?') || ', ' || coalesce(ease, '') FROM calving
UNION ALL SELECT animal_id, test_date, 'Контрольная дойка', coalesce(milk_kg || ' кг', 'удой не определён') FROM milk_test
UNION ALL SELECT h.animal_id, h.date, 'Болезнь', h.raw_text || ' — ' || coalesce(t.drug, '') FROM health_case h LEFT JOIN treatment t ON t.case_id = h.id
UNION ALL SELECT animal_id, date, 'Ветмероприятие', type || CASE result WHEN 'POS' THEN ': ПОЛОЖИТЕЛЬНО' WHEN 'NEG' THEN ': отр.' WHEN 'UNKNOWN' THEN ': результат не определён' ELSE '' END FROM vet_procedure
UNION ALL SELECT m.animal_id, m.date, 'Перемещение', coalesce(f.name, '—') || ' → ' || coalesce(t.name, '—')
  FROM movement m LEFT JOIN ref_item f ON f.id = m.from_group_id LEFT JOIN ref_item t ON t.id = m.to_group_id
UNION ALL SELECT animal_id, date, 'Выбытие', type || ': ' || coalesce(reason, '') FROM disposal
UNION ALL SELECT animal_id, recovered_on, 'Выздоровление', raw_text || coalesce(' — ' || recovery_note, '')
  FROM health_case WHERE recovered_on IS NOT NULL""",
    ):
        con.execute(sql)


def _v4(con):
    """Выданные выписки из паспорта; рождение и поступление в хронологии."""
    view = con.execute("SELECT sql FROM sqlite_master WHERE name = 'v_timeline'").fetchone()[0]
    for sql in (
        """CREATE TABLE passport_issue (
             id INTEGER PRIMARY KEY, number TEXT NOT NULL UNIQUE, animal_id INTEGER NOT NULL,
             purpose TEXT NOT NULL, recipient TEXT, user_id INTEGER NOT NULL REFERENCES app_user(id),
             issued_by_name TEXT NOT NULL, issued_role TEXT NOT NULL, issued_at TEXT NOT NULL,
             snapshot TEXT NOT NULL, checksum TEXT NOT NULL)""",
        'CREATE INDEX ix_passport_issue_animal ON passport_issue(animal_id)',
        """CREATE TRIGGER frozen_passport_issue_update BEFORE UPDATE ON passport_issue
             BEGIN SELECT RAISE(ABORT, 'выданная выписка неизменяема'); END""",
        """CREATE TRIGGER frozen_passport_issue_delete BEFORE DELETE ON passport_issue
             BEGIN SELECT RAISE(ABORT, 'выданная выписка неизменяема'); END""",
        'DROP VIEW v_timeline',
        view + """
UNION ALL SELECT id, birth_date, 'Рождение', coalesce(origin, '') FROM animal
UNION ALL SELECT id, arrival_date, 'Поступление', coalesce(origin, '') FROM animal WHERE arrival_date IS NOT NULL""",
    ):
        con.execute(sql)


def _v5(con):
    """Групповой ввод: какие записи созданы одной операцией (для списка и отмены целиком)."""
    for sql in (
        """CREATE TABLE group_entry (
             id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES app_user(id), request_id TEXT NOT NULL,
             group_name TEXT NOT NULL, type TEXT NOT NULL, date TEXT NOT NULL, product TEXT, series TEXT,
             created_at TEXT NOT NULL DEFAULT (datetime('now')), UNIQUE (user_id, request_id))""",
        """CREATE TABLE group_entry_item (
             entry_id INTEGER NOT NULL REFERENCES group_entry(id), animal_id INTEGER NOT NULL,
             record_id INTEGER NOT NULL, audit_id INTEGER NOT NULL, PRIMARY KEY (entry_id, animal_id))""",
    ):
        con.execute(sql)


MIGRATIONS = [_v1, _v2, _v3, _v4, _v5]


def apply(con):
    version = con.execute('PRAGMA user_version').fetchone()[0]
    for number, step in enumerate(MIGRATIONS[version:], version + 1):
        con.execute('BEGIN IMMEDIATE')
        try:
            step(con)
            con.execute(f'PRAGMA user_version = {number}')
            con.execute('COMMIT')
        except BaseException:
            con.execute('ROLLBACK')
            raise
