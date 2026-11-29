"""Подключение, создание схемы, триггеры аудита, идемпотентная запись."""
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import migrations

AUDITED = ['animal', 'animal_identifier', 'insemination', 'pregnancy_check', 'calving', 'calving_calf',
           'milk_test', 'health_case', 'treatment', 'vet_procedure', 'movement', 'disposal', 'bull',
           'setting', 'decision']
MANUAL = "('ui','api')"  # изменения из этих каналов импорт не перезаписывает
REMOVALS = "('cancel','rollback_delete')"
# натуральные ключи таблиц фактов: по ним импорт узнаёт запись
KEYS = {
    'insemination': ('animal_id', 'date'), 'pregnancy_check': ('insemination_id', 'date'),
    'calving': ('dam_id', 'date'), 'calving_calf': ('calving_id', 'seq'), 'milk_test': ('animal_id', 'test_date'),
    'health_case': ('animal_id', 'date', 'raw_text'), 'treatment': ('case_id', 'drug'),
    'vet_procedure': ('animal_id', 'date', 'type'),
    'movement': ('animal_id', 'date', 'from_group_id', 'to_group_id'), 'disposal': ('act_no',),
}

# Как триггеру определить животное, к которому относится запись (по умолчанию — animal_id).
ANIMAL_OF = {
    'animal': '{r}.id', 'calving': '{r}.dam_id',
    'pregnancy_check': '(SELECT animal_id FROM insemination WHERE id = {r}.insemination_id)',
    'calving_calf': '(SELECT dam_id FROM calving WHERE id = {r}.calving_id)',
    'treatment': '(SELECT animal_id FROM health_case WHERE id = {r}.case_id)',
    'bull': 'NULL', 'setting': 'NULL',
}


def open_db(path):
    """Соединение с уже подготовленной базой (для запросов веб-сервера)."""
    con = sqlite3.connect(path, isolation_level=None, timeout=60,  # транзакциями управляем явно
                          check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute('PRAGMA foreign_keys = ON')
    con.create_function('norm', 1, lambda v: None if v is None else str(v).lower().replace('ё', 'е'),
                        deterministic=True)
    return con


def connect(path):
    """Открыть базу, создать схему, применить миграции и триггеры."""
    con = open_db(path)
    con.executescript((Path(__file__).parent / 'schema.sql').read_text(encoding='utf-8'))
    migrations.apply(con)
    _create_triggers(con)
    return con


def _create_triggers(con):
    ctx = '(SELECT {} FROM session_ctx WHERE id = 1)'
    role = '(SELECT u.role FROM session_ctx s JOIN app_user u ON u.id = s.user_id WHERE s.id = 1)'
    name = ('(SELECT coalesce(u.full_name, u.login) FROM session_ctx s '
            'JOIN app_user u ON u.id = s.user_id WHERE s.id = 1)')
    for t in AUDITED:
        cols = [r['name'] for r in con.execute(f'PRAGMA table_info({t})')]
        obj = lambda p: 'json_object(%s)' % ', '.join(f"'{c}', {p}.{c}" for c in cols)
        for event, action, old, new in (('INSERT', "'insert'", 'NULL', obj('NEW')),
                                        ('UPDATE', "'update'", obj('OLD'), obj('NEW')),
                                        ('DELETE', f"CASE WHEN {ctx.format('channel')} = 'reversal' "
                                                   "THEN 'cancel' ELSE 'rollback_delete' END", obj('OLD'), 'NULL')):
            ref = 'OLD' if event == 'DELETE' else 'NEW'
            animal = ANIMAL_OF.get(t, '{r}.animal_id').format(r=ref)
            if event == 'UPDATE' and 'voided_at' in cols:
                action = "CASE WHEN OLD.voided_at IS NULL AND NEW.voided_at IS NOT NULL THEN 'void' ELSE 'update' END"
            # Без строки в session_ctx user_id = NULL, и запись отклоняется.
            con.execute(f"""CREATE TRIGGER IF NOT EXISTS audit_{t}_{event.lower()} AFTER {event} ON {t} BEGIN
                INSERT INTO audit_log (user_id, role, entity, entity_id, action, old_values, new_values, reason, channel, import_batch_id, animal_id, user_name)
                VALUES ({ctx.format('user_id')}, {role}, '{t}', {ref}.id, {action}, {old}, {new},
                        {ctx.format('reason')}, {ctx.format('channel')}, {ctx.format('batch_id')}, {animal}, {name}); END""")
        con.execute(f"""CREATE TRIGGER IF NOT EXISTS reason_{t} BEFORE UPDATE ON {t}
            WHEN {ctx.format('channel')} <> 'import' AND coalesce(trim({ctx.format('reason')}), '') = ''
            BEGIN SELECT RAISE(ABORT, 'исправление требует причины'); END""")
        con.execute(f"""CREATE TRIGGER IF NOT EXISTS nodelete_{t} BEFORE DELETE ON {t}
            WHEN coalesce({ctx.format('channel')}, '') NOT IN ('rollback', 'reversal')
            BEGIN SELECT RAISE(ABORT, 'физическое удаление запрещено, используйте voided_at'); END""")
    for event in ('UPDATE', 'DELETE'):
        con.execute(f"""CREATE TRIGGER IF NOT EXISTS audit_frozen_{event.lower()} BEFORE {event} ON audit_log
            BEGIN SELECT RAISE(ABORT, 'журнал изменений неизменяем'); END""")


def ensure_user(con, login, role):
    con.execute('INSERT OR IGNORE INTO app_user (login, role) VALUES (?, ?)', (login, role))
    return con.execute('SELECT id FROM app_user WHERE login = ?', (login,)).fetchone()[0]


@contextmanager
def acting(con, user_id, channel, reason=None, batch_id=None):
    """Все записи внутри блока подписываются этим пользователем."""
    con.execute('INSERT OR REPLACE INTO session_ctx VALUES (1, ?, ?, ?, ?)', (user_id, channel, batch_id, reason))
    try:
        yield
    finally:
        con.execute('DELETE FROM session_ctx')


def insert(con, table, values):
    cols = ', '.join(values)
    marks = ', '.join('?' * len(values))
    return con.execute(f'INSERT INTO {table} ({cols}) VALUES ({marks})', list(values.values())).lastrowid


def edited_by_hand(con, table, row_id):
    # id удалённой записи может достаться новой: смотрим только на историю после последнего удаления
    return con.execute(f"""SELECT 1 FROM audit_log WHERE entity = ? AND entity_id = ? AND channel IN {MANUAL}
        AND id > coalesce((SELECT max(id) FROM audit_log WHERE entity = ? AND entity_id = ?
                           AND action IN {REMOVALS}), 0) LIMIT 1""",
                       (table, row_id, table, row_id)).fetchone() is not None


def natural_key(table, values):
    return json.dumps([values[c] for c in KEYS[table]], ensure_ascii=False)


def block_key(con, table, row, reason, user_id):
    """Запретить импорту заново создавать запись с этим натуральным ключом."""
    con.execute('INSERT OR REPLACE INTO blocked_key (table_name, key, reason, user_id) VALUES (?, ?, ?, ?)',
                (table, natural_key(table, row), reason, user_id))


def upsert(con, table, key, values, extra=None):
    """Запись по натуральному ключу. Возвращает (id, статус).
    Статус blocked (id нет): запись отменена или исправлена вручную и не восстанавливается.

    key    — колонки ключа (NULL сравнивается через IS);
    values — сравниваемые колонки;
    extra  — пишутся только при вставке (source, import_row_id).
    Исправленное вручную или аннулированное не перезаписывается (conflict).
    """
    where = ' AND '.join(f'{k} IS ?' for k in key)
    old = con.execute(f'SELECT * FROM {table} WHERE {where}', list(key.values())).fetchone()
    if old is None:
        if table in KEYS and con.execute('SELECT 1 FROM blocked_key WHERE table_name = ? AND key = ?',
                                         (table, natural_key(table, key))).fetchone():
            return None, 'blocked'
        return insert(con, table, {**key, **values, **(extra or {})}), 'inserted'
    changed = {c: v for c, v in values.items() if old[c] != v}
    if not changed:
        return old['id'], 'unchanged'
    if ('voided_at' in old.keys() and old['voided_at']) or edited_by_hand(con, table, old['id']):
        return old['id'], 'conflict'
    update(con, table, old['id'], changed)
    return old['id'], 'updated'


def update(con, table, row_id, changed):
    sets = [f'{c} = ?' for c in changed]
    if any(r['name'] == 'version' for r in con.execute(f'PRAGMA table_info({table})')):
        sets.append('version = version + 1')
    con.execute(f"UPDATE {table} SET {', '.join(sets)} WHERE id = ?", [*changed.values(), row_id])
