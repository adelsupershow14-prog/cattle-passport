"""Исправление и отмена (сторнирование) уже внесённых записей.

Исправление меняет запись и пишет в журнал старые и новые значения.
Отмена убирает запись из учёта: полный снимок остаётся в таблице reversal и в журнале,
а импорт больше не создаёт отменённую запись из файла.
"""
import json

from .. import db, normalize as n, settings
from . import access, events
from .core import Blocked, Forbidden, Invalid, NotFound, require_text, writing
from .fields import (EASE, HOSPITAL, days, event_date, flag, movement_kind, option, ranged, ref_id, required, text)

# вид записи -> (таблица, право на этот вид событий, название)
TYPES = {
    'insemination': ('insemination', 'insemination', 'Осеменение'),
    'pregnancy_check': ('pregnancy_check', 'pregnancy_check', 'УЗИ'),
    'calving': ('calving', 'calving', 'Отёл'),
    'calf': ('calving_calf', 'calving', 'Телёнок'),
    'milk_test': ('milk_test', 'milk_test', 'Контрольная дойка'),
    'health': ('treatment', 'health', 'Болезнь и лечение'),
    'recovery': ('health_case', 'health', 'Выздоровление'),
    'vet_procedure': ('vet_procedure', 'vet_procedure', 'Ветмероприятие'),
    'movement': ('movement', 'movement', 'Перемещение'),
    'disposal': ('disposal', 'disposal', 'Выбытие'),
}
ANIMAL_SQL = {
    'pregnancy_check': 'SELECT i.animal_id FROM insemination i WHERE i.id = :insemination_id',
    'calving_calf': 'SELECT dam_id FROM calving WHERE id = :calving_id',
    'treatment': 'SELECT animal_id FROM health_case WHERE id = :case_id',
}
# флаги, ссылающиеся на запись по id: при отмене убираются, чтобы не достаться новой записи
FLAG_REFS = {
    'insemination': (('RP-01', 'RP-02'), 'ins'), 'calving': (('RP-03', 'RP-04', 'CL-01', 'ML-02'), 'calv'),
    'calving_calf': (('PD-03', 'CL-02', 'CL-03'), None), 'milk_test': (('ML-03', 'ML-04', 'ML-05'), 'milk'),
    'health_case': ((), 'case'), 'treatment': (('VT-03',), None), 'vet_procedure': (('VT-01', 'VT-02'), 'vet'),
    'movement': (('MV-01',), 'move'),
}
CALF_LINKS = [('insemination', 'animal_id'), ('calving', 'dam_id'), ('milk_test', 'animal_id'),
              ('health_case', 'animal_id'), ('vet_procedure', 'animal_id'), ('movement', 'animal_id'),
              ('disposal', 'animal_id'), ('animal', 'dam_id')]


def provenance(con, animal_id):
    """({(таблица, id): автор ручной записи}, {(таблица, id) исправленных вручную}) по журналу животного."""
    authors, edited = {}, set()
    for r in con.execute("""SELECT entity, entity_id, action, channel, user_id, user_name, occurred_at FROM audit_log
            WHERE animal_id = ? ORDER BY id""", (animal_id,)):
        key = (r['entity'], r['entity_id'])
        if r['action'] in ('cancel', 'rollback_delete'):
            authors.pop(key, None)
            edited.discard(key)
        elif r['channel'] == 'ui' and r['action'] == 'insert':
            authors[key] = {'user_id': r['user_id'], 'name': r['user_name'], 'at': r['occurred_at']}
        elif r['channel'] == 'ui':
            edited.add(key)
    return authors, edited


def from_file(row):
    """Запись пришла из файла: импортом или привязкой строки карантина."""
    return row['source'] != 'manual' or row['import_row_id'] is not None


def _fresh(con, at):
    hours = settings.load(con)['operator_edit_hours']
    return con.execute("SELECT julianday('now') - julianday(?) <= ? / 24.0", (at, hours)).fetchone()[0] == 1


def rights(con, user, kind, row, author):
    """(можно исправить, можно отменить, почему нельзя исправить)"""
    table, event, _ = TYPES[kind]
    cancel_any = user.can('record.cancel_any') and kind != 'calf'
    reason = None
    if not user.can(f'event.{event}'):
        reason = 'эти записи ведёт другая роль'
    elif user.role == 'operator' and (not author or author['user_id'] != user.id):
        reason = 'оператор исправляет только свои записи'
    elif user.role == 'operator' and not _fresh(con, author['at']):
        reason = 'срок самостоятельного исправления истёк: обратитесь к зоотехнику'
    elif user.role == 'vet' and kind == 'movement':
        hospital = ref_id_of(con, HOSPITAL)
        if hospital not in (row['from_group_id'], row['to_group_id']):
            reason = 'ветврач ведёт только перемещения госпиталя'
    allowed = reason is None
    return allowed, cancel_any or (allowed and kind != 'calf'), reason


def ref_id_of(con, group):
    r = con.execute("SELECT id FROM ref_item WHERE kind = 'group' AND name = ?", (group,)).fetchone()
    return r[0] if r else None


def _load(con, user, kind, record_id):
    if kind not in TYPES:
        raise NotFound('Неизвестный вид записи')
    table = TYPES[kind][0]
    row = con.execute(f'SELECT * FROM {table} WHERE id = ?', (record_id,)).fetchone()
    if row is None or (kind == 'recovery' and row['recovered_on'] is None):
        raise NotFound('Запись не найдена или уже отменена')
    if table in ANIMAL_SQL:
        animal_id = con.execute(ANIMAL_SQL[table], dict(row)).fetchone()[0]
    else:
        animal_id = row['dam_id' if table == 'calving' else 'animal_id']
    access.require_animal(con, user, animal_id)
    title = {'pregnancy_check': 'УЗИ', 'calf': 'Отёл', 'health': 'Болезнь'}.get(kind, TYPES[kind][2])
    section = access.EVENT_SECTION[title]
    if section not in access.sections(user):
        raise Forbidden('Этот раздел недоступен вашей роли')
    authors, _ = provenance(con, animal_id)
    author = authors.get((table, record_id))
    if not access.in_zone(con, user, animal_id) and (not author or author['user_id'] != user.id):
        raise Forbidden('Вне вашего участка доступны только ваши записи')
    return row, animal_id, author


def _version(con, kind, row):
    if kind == 'health':
        case = con.execute('SELECT version FROM health_case WHERE id = ?', (row['case_id'],)).fetchone()
        return row['version'] + case[0]
    return row['version']


def _values(con, kind, row):
    """Текущие значения в том виде, в каком их присылает форма."""
    name = lambda i: i and con.execute('SELECT name FROM ref_item WHERE id = ?', (i,)).fetchone()[0]
    keys = {
        'insemination': ('date', 'bull_id', 'sexed', 'technician', 'heat_method'),
        'pregnancy_check': ('date', 'result'),
        'calving': ('date', 'ease', 'lactation_no', 'retained_placenta', 'note'),
        'calf': ('sex', 'weight_kg'),
        'milk_test': ('milk_kg', 'fat_pct', 'protein_pct', 'scc'),
        'health': ('drug', 'dose_text', 'route', 'course_days', 'milk_hold_days', 'vet'),
        'recovery': (),
        'vet_procedure': ('date', 'type', 'product', 'series', 'result'),
        'movement': ('date', 'reason'),
        'disposal': ('date', 'type', 'reason', 'live_weight_kg', 'act_no'),
    }[kind]
    out = {k: row[k] for k in keys}
    if kind == 'milk_test':
        out['date'] = row['test_date']
    if kind == 'movement':
        out.update(from_group=name(row['from_group_id']), to_group=name(row['to_group_id']))
    if kind == 'health':
        case = con.execute('SELECT * FROM health_case WHERE id = ?', (row['case_id'],)).fetchone()
        out.update(date=case['date'], diagnosis=name(case['diagnosis_id']), udder_quarter=case['udder_quarter'],
                   note=row['comment'])
    if kind == 'recovery':
        override = con.execute('SELECT max(hold_override) FROM treatment WHERE case_id = ?', (row['id'],)).fetchone()[0]
        out.update(date=row['recovered_on'], note=row['recovery_note'], hold_until=override, confirm_shorter=False)
    return out


def get(con, user, kind, record_id):
    row, animal_id, author = _load(con, user, kind, record_id)
    can_edit, can_cancel, why = rights(con, user, kind, row, author)
    return {'type': kind, 'id': record_id, 'title': TYPES[kind][2], 'animal_id': animal_id,
            'version': _version(con, kind, row), 'values': _values(con, kind, row),
            'can_edit': can_edit, 'can_cancel': can_cancel, 'why': why, 'author': author and author['name']}


class Edit:
    def __init__(self, con, user, row, animal_id, values, reason):
        self.con, self.user, self.row, self.data, self.reason = con, user, row, values, reason
        self.animal = con.execute('SELECT * FROM animal WHERE id = ?', (animal_id,)).fetchone()
        gone = con.execute('SELECT date FROM disposal WHERE animal_id = ?', (animal_id,)).fetchone()
        self.gone = gone[0] if gone else None
        self.changed = False

    def date(self, ignore_disposal=False):
        return event_date(self.data, self.animal['birth_date'], None if ignore_disposal else self.gone)

    def save(self, table, row, **values):
        changes = {k: v for k, v in values.items() if row[k] != v}
        if not changes:
            return
        keys = db.KEYS.get(table, ())
        # запись из файла сменила ключ: прежний ключ импорт не должен создать заново
        if set(changes) & set(keys) and from_file(row):
            db.block_key(self.con, table, row, f'исправлено: {self.reason}', self.user.id)
        db.update(self.con, table, row['id'], changes)
        self.changed = True

    def insemination(self):
        date = self.date()
        if self.con.execute('SELECT 1 FROM pregnancy_check WHERE insemination_id = ? AND date <= ?',
                            (self.row['id'], date)).fetchone():
            raise Invalid('Дата осеменения должна быть раньше его УЗИ')
        bull = self.con.execute('SELECT id FROM bull WHERE id = ?',
                                (ranged(self.data, 'bull_id', 1, 2 ** 53, 'бык', n.integer, need=True),)).fetchone()
        if not bull:
            raise Invalid('Выберите быка')
        self.save('insemination', self.row, date=date, bull_id=bull[0], sexed=flag(self.data, 'sexed'),
                  technician=text(self.data, 'technician'), heat_method=text(self.data, 'heat_method'))

    def pregnancy_check(self):
        date = self.date()
        ins = self.con.execute('SELECT date FROM insemination WHERE id = ?', (self.row['insemination_id'],)).fetchone()
        if date <= ins[0]:
            raise Invalid('УЗИ должно быть позже осеменения')
        self.save('pregnancy_check', self.row, date=date,
                  result=option(self.data, 'result', ('PREGNANT', 'OPEN'), 'результат УЗИ'))

    def calving(self):
        date = self.date()
        dam, old = self.animal['id'], self.row
        if days(self.animal['birth_date'], date) < events.MIN_DAM_AGE_DAYS:
            raise Invalid('Животное слишком молодо для отёла')
        if date != old['date']:
            near = self.con.execute("""SELECT date FROM calving WHERE dam_id = ? AND id <> ?
                AND abs(julianday(date) - julianday(?)) < 250""", (dam, old['id'], date)).fetchone()
            if near:
                raise Invalid(f'Уже есть отёл {near[0]}: интервал меньше 250 дней')
        self.save('calving', old, date=date, ease=option(self.data, 'ease', EASE, 'ход отёла'),
                  lactation_no=ranged(self.data, 'lactation_no', 0, 20, 'номер лактации', n.integer, need=True),
                  retained_placenta=flag(self.data, 'retained_placenta'), note=text(self.data, 'note'))
        if date != old['date']:
            for calf in self.con.execute("""SELECT a.* FROM calving_calf c JOIN animal a ON a.id = c.calf_animal_id
                    WHERE c.calving_id = ? AND a.source = 'manual'""", (old['id'],)).fetchall():
                if self.con.execute("""SELECT 1 FROM v_timeline WHERE animal_id = ? AND date < ?
                        AND event <> 'Рождение'""", (calf['id'], date)).fetchone():
                    raise Invalid('У телёнка есть события раньше новой даты отёла')
                self.save('animal', calf, birth_date=date)
                for i in self.con.execute('SELECT * FROM animal_identifier WHERE animal_id = ?', (calf['id'],)).fetchall():
                    self.save('animal_identifier', i, valid_from=date)
            relink_milk(self.con, dam)

    def calf(self):
        sex = option(self.data, 'sex', ('F', 'M'), 'пол телёнка')
        self.save('calving_calf', self.row, sex=sex, weight_kg=ranged(self.data, 'weight_kg', 10, 80, 'вес телёнка'))
        card = self.con.execute("SELECT * FROM animal WHERE id = ? AND source = 'manual'",
                                (self.row['calf_animal_id'],)).fetchone()
        if card and card['sex'] != sex:
            if sex == 'M' and self.con.execute("""SELECT 1 FROM v_timeline WHERE animal_id = ?
                    AND event IN ('Осеменение','УЗИ','Отёл','Контрольная дойка')""", (card['id'],)).fetchone():
                raise Invalid('У телёнка есть события, возможные только для самки')
            self.save('animal', card, sex=sex)

    def milk_test(self):
        date = self.date()
        calving = self.con.execute('SELECT id, date FROM calving WHERE dam_id = ? AND date <= ? ORDER BY date DESC LIMIT 1',
                                   (self.animal['id'], date)).fetchone()
        if not calving:
            raise Invalid('До этой даты у животного нет отёла')
        kg = events.milk_amount(self.con, self.data)
        values = dict(test_date=date, milk_kg=kg, **events.milk_lab(self.data))
        if kg != self.row['milk_kg']:
            values['milk_raw'] = str(kg)
        if date != self.row['test_date']:
            values.update(calving_id=calving['id'], dim_src=days(calving['date'], date))
        self.save('milk_test', self.row, **values)

    def health(self):
        date = self.date()
        case = self.con.execute('SELECT * FROM health_case WHERE id = ?', (self.row['case_id'],)).fetchone()
        diagnosis, quarter, raw = events.diagnosis_fields(self.data)
        diagnosis_id = ref_id(self.con, 'diagnosis', diagnosis)
        values = dict(date=date)
        if diagnosis_id != case['diagnosis_id'] or quarter != case['udder_quarter']:
            values.update(diagnosis_id=diagnosis_id, udder_quarter=quarter, raw_text=raw)  # иначе текст журнала сохраняется
        self.save('health_case', case, **values)
        fields = events.treatment_fields(self.con, self.user, self.data, date)
        same = (date == case['date'] and fields['course_days'] == self.row['course_days']
                and fields['milk_hold_days'] == self.row['milk_hold_days'])
        if self.row['hold_override'] and same:  # назначенный конец ожидания сохраняется
            fields['milk_hold_until'] = self.row['hold_override']
        else:
            fields['hold_override'] = None
        self.save('treatment', self.row, drug=required(self.data, 'drug', 'препарат'), **fields)

    def recovery(self):
        before = self.con.total_changes
        if (self.data.get('date'), self.data.get('note'), self.data.get('hold_until')) == self.initial:
            return
        events.close_case(self.con, self.row, self.date(), self.data)
        self.changed = self.con.total_changes > before

    def vet_procedure(self):
        values = dict(date=self.date(), **events.procedure_fields(self.data))
        if values['result'] != self.row['result']:
            values['result_raw'] = None
        self.save('vet_procedure', self.row, **values)

    def movement(self):
        date = self.date()
        source, target = text(self.data, 'from_group'), text(self.data, 'to_group')
        for g in (source, target):
            if g is not None and g not in set(n.GROUPS.values()):
                raise Invalid('Неизвестная группа')
        events.check_movement(self.user, source, target)
        self.save('movement', self.row, date=date, reason=text(self.data, 'reason'),
                  kind=movement_kind(source, target),
                  from_group_id=ref_id(self.con, 'group', source) if source else None,
                  to_group_id=ref_id(self.con, 'group', target) if target else None)

    def disposal(self):
        date = self.date(ignore_disposal=True)
        events.check_nothing_after(self.con, self.animal['id'], date)
        self.save('disposal', self.row, date=date, **events.disposal_fields(self.con, self.data))
        if date != self.row['date']:
            for i in self.con.execute('SELECT * FROM animal_identifier WHERE animal_id = ?',
                                      (self.animal['id'],)).fetchall():
                self.save('animal_identifier', i, valid_to=date)


def relink_milk(con, dam_id):
    """Лактация контрольной дойки определяется отёлами."""
    for t in con.execute("""SELECT m.id, m.calving_id, (SELECT c.id FROM calving c WHERE c.dam_id = m.animal_id
              AND c.date <= m.test_date ORDER BY c.date DESC LIMIT 1) AS actual
            FROM milk_test m WHERE m.animal_id = ?""", (dam_id,)).fetchall():
        if t['calving_id'] != t['actual']:
            db.update(con, 'milk_test', t['id'], {'calving_id': t['actual']})


def edit(con, user, kind, record_id, data):
    """data: изменяемые поля, reason, version (из GET — защита от одновременной правки)."""
    reason = require_text(data.get('reason'), 'причину исправления')
    with writing(con, user, reason):
        row, animal_id, author = _load(con, user, kind, record_id)
        allowed, _, why = rights(con, user, kind, row, author)
        if not allowed:
            raise Forbidden(f'Исправить нельзя: {why}')
        if 'version' in data and data['version'] != _version(con, kind, row):
            raise Blocked('Запись уже изменил другой пользователь: откройте её заново')
        values = _values(con, kind, row)
        initial = (values.get('date'), values.get('note'), values.get('hold_until'))
        values.update({k: v for k, v in data.items() if k in values})
        change = Edit(con, user, row, animal_id, values, reason)
        change.initial = initial
        getattr(change, kind)()
        if not change.changed:
            raise Invalid('Нет изменений')
    return {'ok': True}


class Reversal:
    def __init__(self, con, user, reason):
        self.con, self.user, self.reason, self.snapshot = con, user, reason, []

    def remove(self, table, row):
        self.snapshot.append({'table': table, 'row': dict(row)})
        # запись из файла не должна вернуться при следующем импорте
        if table in db.KEYS and from_file(row):
            db.block_key(self.con, table, row, f'отменено: {self.reason}', self.user.id)
        if table in FLAG_REFS:
            rules, prefix = FLAG_REFS[table]
            for rule in rules:
                self.con.execute('DELETE FROM dq_issue WHERE rule = ? AND ref = ?', (rule, str(row['id'])))
            if prefix:
                self.con.execute("DELETE FROM dq_issue WHERE rule = 'ST-02' AND ref = ?", (f"{prefix}:{row['id']}",))
        self.con.execute(f'DELETE FROM {table} WHERE id = ?', (row['id'],))

    def all(self, table, where, *args):
        for row in self.con.execute(f'SELECT * FROM {table} WHERE {where}', args).fetchall():
            self.remove(table, row)

    def insemination(self, row):
        self.all('pregnancy_check', 'insemination_id = ?', row['id'])
        self.remove('insemination', row)

    def calving(self, row):
        calves = self.con.execute('SELECT * FROM calving_calf WHERE calving_id = ? ORDER BY seq', (row['id'],)).fetchall()
        for link in calves:
            card = self.con.execute("SELECT * FROM animal WHERE id = ? AND source = 'manual'",
                                    (link['calf_animal_id'],)).fetchone()
            self.remove('calving_calf', link)
            if card is None:
                continue  # карточка из файла остаётся
            used = [t for t, column in CALF_LINKS
                    if self.con.execute(f'SELECT 1 FROM {t} WHERE {column} = ?', (card['id'],)).fetchone()]
            if used:
                raise Blocked('Отменить отёл нельзя: у телёнка уже есть записи',
                              [f"Сначала отмените записи телёнка № {link['inv_raw']}"])
            self.con.execute('DELETE FROM dq_issue WHERE animal_id = ?', (card['id'],))
            self.all('animal_identifier', 'animal_id = ?', card['id'])
            self.remove('animal', card)
        # дойки этой лактации временно без отёла, затем привязываются к предыдущему
        for t in self.con.execute('SELECT id FROM milk_test WHERE calving_id = ?', (row['id'],)).fetchall():
            db.update(self.con, 'milk_test', t[0], {'calving_id': None})
        self.remove('calving', row)
        relink_milk(self.con, row['dam_id'])

    def health(self, row):
        case_id = row['case_id']
        self.remove('treatment', row)
        if not self.con.execute('SELECT 1 FROM treatment WHERE case_id = ?', (case_id,)).fetchone():
            self.all('health_case', 'id = ?', case_id)

    def recovery(self, row):
        """Отмена выздоровления: случай снова открыт, ожидание по молоку расчётное."""
        self.snapshot.append({'table': 'health_case', 'row': dict(row)})
        db.update(self.con, 'health_case', row['id'], {'recovered_on': None, 'recovery_note': None})
        cfg = settings.load(self.con)
        for t in self.con.execute('SELECT * FROM treatment WHERE case_id = ? AND hold_override IS NOT NULL',
                                  (row['id'],)).fetchall():
            self.snapshot.append({'table': 'treatment', 'row': dict(t)})
            until = settings.milk_hold_until(row['date'], t['course_days'], t['milk_hold_days'], cfg)
            db.update(self.con, 'treatment', t['id'], {'hold_override': None, 'milk_hold_until': until})

    def disposal(self, row):
        self.remove('disposal', row)
        for i in self.con.execute('SELECT id FROM animal_identifier WHERE animal_id = ? AND valid_to IS NOT NULL',
                                  (row['animal_id'],)).fetchall():
            db.update(self.con, 'animal_identifier', i[0], {'valid_to': None})


def cancel(con, user, kind, record_id, data):
    reason = require_text(data.get('reason'), 'причину отмены')
    with writing(con, user, reason, channel='reversal'):
        removed = remove(con, user, kind, record_id, reason, data)
    return {'ok': True, 'removed': removed}


def remove(con, user, kind, record_id, reason, data=None):
    """Отменить запись внутри уже открытой транзакции writing(..., channel='reversal')."""
    row, animal_id, author = _load(con, user, kind, record_id)
    _, allowed, why = rights(con, user, kind, row, author)
    if not allowed:
        raise Forbidden('Телёнка отменяют вместе с отёлом' if kind == 'calf' else f'Отменить нельзя: {why}')
    if data and 'version' in data and data['version'] != _version(con, kind, row):
        raise Blocked('Запись уже изменил другой пользователь: откройте её заново')
    reversal = Reversal(con, user, reason)
    table = TYPES[kind][0]
    method = getattr(reversal, kind, None)
    if method:
        method(row)
    else:
        reversal.remove(table, row)
    db.insert(con, 'reversal', dict(record_type=kind, record_id=record_id, animal_id=animal_id, reason=reason,
                                    user_id=user.id, snapshot=json.dumps(reversal.snapshot, ensure_ascii=False)))
    return len(reversal.snapshot)
