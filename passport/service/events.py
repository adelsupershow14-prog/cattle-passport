"""Ручной ввод событий и правка карточки. Исправление и отмена — в records.py."""
from .. import db, normalize as n, settings
from . import access
from .core import Forbidden, Invalid, NotFound, as_id, require_text, writing
from .fields import (DISPOSAL_TYPES, EASE, HOSPITAL, days, event_date, flag, movement_kind, option, ranged,
                     ref_id, required, text)

MIN_DAM_AGE_DAYS = 450


class Entry:
    """Контекст добавления события одному животному."""

    def __init__(self, con, user, animal_id, data):
        self.con, self.user, self.data = con, user, data
        a = con.execute('SELECT * FROM animal WHERE id = ?', (animal_id,)).fetchone()
        if a is None or a['record_state'] == 'merged':
            raise NotFound('Животное не найдено')
        if a['record_state'] == 'suspect_duplicate':
            raise Invalid('Карточка отмечена как возможный дубль: сначала разберите её')
        self.animal = a
        gone = con.execute('SELECT date FROM disposal WHERE animal_id = ?', (animal_id,)).fetchone()
        self.gone = gone[0] if gone else None

    def date(self):
        return event_date(self.data, self.animal['birth_date'], self.gone)

    def female(self):
        if self.animal['sex'] != 'F':
            raise Invalid('Событие возможно только для самки')

    def add(self, table, **values):
        return db.insert(self.con, table, {**values, 'source': 'manual'})

    # ---------- виды событий ----------

    def insemination(self):
        self.female()
        date = self.date()
        bull = self.con.execute('SELECT id FROM bull WHERE id = ?',
                                (as_id(self.data.get('bull_id'), 'быка'),)).fetchone()
        if not bull:
            raise Invalid('Выберите быка')
        return 'insemination', self.add(
            'insemination', animal_id=self.animal['id'], date=date, bull_id=bull[0],
            sexed=flag(self.data, 'sexed'), technician=text(self.data, 'technician'),
            heat_method=text(self.data, 'heat_method'))

    def pregnancy_check(self):
        date = self.date()
        ins = self.con.execute('SELECT * FROM insemination WHERE id = ? AND animal_id = ?',
                               (as_id(self.data.get('insemination_id'), 'осеменение'), self.animal['id'])).fetchone()
        if not ins:
            raise Invalid('Выберите осеменение этого животного')
        if date <= ins['date']:
            raise Invalid('УЗИ должно быть позже осеменения')
        return 'pregnancy_check', self.add(
            'pregnancy_check', insemination_id=ins['id'], date=date,
            result=option(self.data, 'result', ('PREGNANT', 'OPEN'), 'результат УЗИ'))

    def calving(self):
        self.female()
        date = self.date()
        dam = self.animal['id']
        if days(self.animal['birth_date'], date) < MIN_DAM_AGE_DAYS:
            raise Invalid('Животное слишком молодо для отёла')
        near = self.con.execute('SELECT date FROM calving WHERE dam_id = ? AND abs(julianday(date) - julianday(?)) < 250',
                                (dam, date)).fetchone()
        if near:
            raise Invalid(f'Уже есть отёл {near[0]}: интервал меньше 250 дней')
        previous = self.con.execute('SELECT max(lactation_no) FROM calving WHERE dam_id = ? AND date < ?',
                                    (dam, date)).fetchone()[0]
        calves = self.data.get('calves')
        if not isinstance(calves, list) or not 1 <= len(calves) <= 3 or not all(isinstance(c, dict) for c in calves):
            raise Invalid('Укажите от одного до трёх телят')
        number = ranged(self.data, 'lactation_no', 1, 20, 'номер лактации', n.integer) or (previous or 0) + 1
        cid = self.add('calving', dam_id=dam, date=date, lactation_no=number,
                       ease=option(self.data, 'ease', EASE, 'ход отёла'),
                       retained_placenta=flag(self.data, 'retained_placenta'), note=text(self.data, 'note'))
        sire = self.con.execute("""SELECT i.bull_id FROM insemination i JOIN pregnancy_check p ON p.insemination_id = i.id
            WHERE i.animal_id = ? AND p.result = 'PREGNANT' AND julianday(?) - julianday(i.date) BETWEEN 250 AND 300
            ORDER BY i.date DESC LIMIT 1""", (dam, date)).fetchone()
        for seq, calf in enumerate(calves, 1):
            sex = option(calf, 'sex', ('F', 'M'), 'пол телёнка')
            alive = flag(calf, 'alive', True)
            inv = n.inv(text(calf, 'inv'))
            calf_id = None
            if alive:
                if not inv:
                    raise Invalid('Живому телёнку нужен инвентарный номер')
                busy = self.con.execute("""SELECT 1 FROM animal_identifier i JOIN animal a ON a.id = i.animal_id
                    WHERE i.kind = 'INV' AND i.value = ? AND a.record_state <> 'merged'
                      AND (i.valid_to IS NULL OR i.valid_to >= ?)""", (inv, date)).fetchone()
                if busy:
                    raise Invalid(f'Инв. № {inv} занят другим животным')
                calf_id = self.add('animal', sex=sex, birth_date=date, dam_id=dam, record_state='active',
                                   sire_bull_id=sire[0] if sire else None, origin='собственного воспроизводства')
                self.add('animal_identifier', animal_id=calf_id, kind='INV', value=inv, raw_value=inv, valid_from=date)
            self.add('calving_calf', calving_id=cid, seq=seq, calf_animal_id=calf_id, inv_raw=inv, sex=sex,
                     weight_kg=ranged(calf, 'weight_kg', 10, 80, 'вес телёнка'), alive=alive,
                     lactation_no_src=number)
        return 'calving', cid

    def milk_test(self):
        self.female()
        date = self.date()
        calving = self.con.execute('SELECT id, date FROM calving WHERE dam_id = ? AND date <= ? ORDER BY date DESC LIMIT 1',
                                   (self.animal['id'], date)).fetchone()
        if not calving:
            raise Invalid('До этой даты у животного нет отёла')
        kg = milk_amount(self.con, self.data)
        return 'milk_test', self.add(
            'milk_test', animal_id=self.animal['id'], test_date=date, calving_id=calving['id'], milk_kg=kg,
            milk_raw=str(kg), **milk_lab(self.data), dim_src=days(calving['date'], date))

    def health(self):
        date = self.date()
        diagnosis, quarter, raw = diagnosis_fields(self.data)
        drug = required(self.data, 'drug', 'препарат')
        case = self.con.execute('''SELECT id, recovered_on FROM health_case
                                WHERE animal_id = ? AND date = ? AND raw_text = ?''',
                                (self.animal['id'], date, raw)).fetchone()
        if case and case['recovered_on']:
            raise Invalid('Этот случай уже закрыт выздоровлением: отмените закрытие или укажите другую дату')
        cid = case[0] if case else self.add(
            'health_case', animal_id=self.animal['id'], date=date, raw_text=raw, udder_quarter=quarter,
            diagnosis_id=ref_id(self.con, 'diagnosis', diagnosis))
        return 'health', self.add('treatment', case_id=cid, drug=drug,
                                  **treatment_fields(self.con, self.user, self.data, date))

    def recovery(self):
        """Выздоровление: закрыть незакрытый случай, при необходимости назначить конец ожидания по молоку."""
        case = self.con.execute('SELECT * FROM health_case WHERE id = ? AND animal_id = ?',
                                (as_id(self.data.get('case_id'), 'случай лечения'), self.animal['id'])).fetchone()
        if not case:
            raise Invalid('Выберите случай лечения этого животного')
        if case['recovered_on']:
            raise Invalid(f"Случай уже закрыт {case['recovered_on']}")
        close_case(self.con, case, self.date(), self.data)
        return 'recovery', case['id']

    def vet_procedure(self):
        date = self.date()
        return 'vet_procedure', self.add('vet_procedure', animal_id=self.animal['id'], date=date,
                                         **procedure_fields(self.data))

    def movement(self):
        date = self.date()
        aid = self.animal['id']
        groups = set(n.GROUPS.values())
        target = text(self.data, 'to_group')
        source = text(self.data, 'from_group')
        for g in (source, target):
            if g is not None and g not in groups:
                raise Invalid('Неизвестная группа')
        # ветврач не задаёт «откуда» сам: иначе ограничение «только госпиталь» можно обойти
        if source is None or self.user.role == 'vet':  # группа на дату перемещения
            last = self.con.execute("""SELECT m.kind, f.name, t.name FROM movement m
                LEFT JOIN ref_item f ON f.id = m.from_group_id LEFT JOIN ref_item t ON t.id = m.to_group_id
                WHERE m.animal_id = ? AND m.date <= ? ORDER BY m.date DESC, m.id DESC LIMIT 1""", (aid, date)).fetchone()
            source = (HOSPITAL if last and last[0] == 'hospital_in' else last[2]) if last else None
        check_movement(self.user, source, target)
        return 'movement', self.add(
            'movement', animal_id=aid, date=date, kind=movement_kind(source, target),
            reason=text(self.data, 'reason'),
            from_group_id=ref_id(self.con, 'group', source) if source else None,
            to_group_id=ref_id(self.con, 'group', target) if target else None)

    def disposal(self):
        date = self.date()
        aid = self.animal['id']
        if self.gone:
            raise Invalid(f'Животное уже выбыло {self.gone}')
        check_nothing_after(self.con, aid, date)
        record = self.add('disposal', animal_id=aid, date=date, **disposal_fields(self.con, self.data))
        for i in self.con.execute('SELECT id FROM animal_identifier WHERE animal_id = ?', (aid,)).fetchall():
            db.update(self.con, 'animal_identifier', i[0], {'valid_to': date})
        return 'disposal', record


# ---------- общие проверки ----------

def milk_amount(con, data):
    cfg = settings.load(con)
    kg = ranged(data, 'milk_kg', -1e9, 1e9, 'удой')
    if kg is None or settings.milk_value(kg, cfg) is None:
        raise Invalid(f"Удой должен быть больше {cfg['milk_min_kg']} и меньше {cfg['milk_max_kg']} кг")
    return kg


def milk_lab(data):
    return dict(fat_pct=ranged(data, 'fat_pct', 0, 15, 'жир, %'),
                protein_pct=ranged(data, 'protein_pct', 0, 10, 'белок, %'),
                scc=ranged(data, 'scc', 0, 100000, 'соматические клетки', n.integer))


def diagnosis_fields(data):
    diagnosis = option(data, 'diagnosis', set(n.DIAGNOSES.values()), 'диагноз')
    quarter = text(data, 'udder_quarter', 10)
    return diagnosis, quarter, f'{diagnosis} ({quarter} четв.)' if quarter else diagnosis


def treatment_fields(con, user, data, date):
    course = ranged(data, 'course_days', 1, 60, 'курс, дней', n.integer, need=True)
    hold = ranged(data, 'milk_hold_days', 0, 120, 'ожидание по молоку, дней', n.integer, need=True)
    return dict(comment=text(data, 'note'), dose_text=text(data, 'dose_text'), route=text(data, 'route'), course_days=course,
                milk_hold_days=hold, vet=text(data, 'vet') or user.full_name or user.login,
                milk_hold_until=settings.milk_hold_until(date, course, hold, settings.load(con)))


def close_case(con, case, date, data):
    """Дата выздоровления и, если указана, дата конца ожидания по молоку (включительно)."""
    if date < case['date']:
        raise Invalid('Выздоровление не может быть раньше начала лечения')
    db.update(con, 'health_case', case['id'], {'recovered_on': date, 'recovery_note': text(data, 'note')})
    until = text(data, 'hold_until')
    cfg = settings.load(con)
    treatments = con.execute('SELECT * FROM treatment WHERE case_id = ? ORDER BY id', (case['id'],)).fetchall()
    calculated = {t['id']: settings.milk_hold_until(case['date'], t['course_days'], t['milk_hold_days'], cfg)
                  for t in treatments}
    if until is None:
        for t in treatments:
            if t['hold_override']:
                db.update(con, 'treatment', t['id'], {'hold_override': None, 'milk_hold_until': calculated[t['id']]})
        return
    until = n.date(until)
    if until < case['date'] or days(case['date'], until) > 180:
        raise Invalid('Конец ожидания по молоку: от начала лечения и не дальше 180 дней')
    planned = max(filter(None, [*calculated.values(), *(t['milk_hold_until'] for t in treatments)]), default=None)
    if planned and until < planned and not flag(data, 'confirm_shorter'):
        raise Invalid(f'Дата раньше расчётной ({planned}). Если сокращаете ожидание осознанно, отметьте подтверждение.')
    holding = [t for t in treatments if t['milk_hold_until']] or treatments[-1:]
    for t in holding:
        db.update(con, 'treatment', t['id'], {'hold_override': until, 'milk_hold_until': until})


def procedure_fields(data):
    return dict(type=required(data, 'type', 'мероприятие'), product=text(data, 'product'),
                series=text(data, 'series'),
                result=option(data, 'result', ('NEG', 'POS', 'UNKNOWN', 'NA'), 'результат'))


def disposal_fields(con, data):
    kinds = {r[0] for r in con.execute('SELECT DISTINCT type FROM disposal')} | set(DISPOSAL_TYPES)
    return dict(type=option(data, 'type', kinds, 'вид выбытия'), reason=required(data, 'reason', 'причину'),
                live_weight_kg=ranged(data, 'live_weight_kg', 10, 1500, 'живой вес'),
                act_no=required(data, 'act_no', 'номер акта'))


def check_movement(user, source, target):
    if source == target:
        raise Invalid('Животное уже в этой группе')
    if target is None and source != HOSPITAL:
        raise Invalid('Выберите группу назначения')
    if user.role == 'vet' and HOSPITAL not in (source, target):
        raise Forbidden('Ветврач переводит только в госпиталь и из него')


def check_nothing_after(con, animal_id, date):
    later = con.execute("""SELECT date, event FROM v_timeline WHERE animal_id = ? AND date > ? AND event <> 'Выбытие'
        LIMIT 1""", (animal_id, date)).fetchone()
    if later:
        raise Invalid(f'Есть событие позже этой даты: {later[1]} {later[0]}')


KINDS = ('insemination', 'pregnancy_check', 'calving', 'milk_test', 'health', 'recovery', 'vet_procedure',
         'movement', 'disposal')


def add_event(con, user, animal_id, kind, data, after=None):
    """after(record_type, record_id) выполняется в той же транзакции."""
    if kind not in KINDS:
        raise NotFound('Неизвестный вид события')
    user.require(f"event.{'health' if kind == 'recovery' else kind}")
    reason = text(data, 'comment') or 'Внесено через интерфейс'
    with writing(con, user, reason):
        access.require_animal(con, user, animal_id)
        record_type, record_id = getattr(Entry(con, user, animal_id, data), kind)()
        if after:
            after(record_type, record_id)
    return {'ok': True, 'record': {'type': record_type, 'id': record_id}}


def edit_animal(con, user, animal_id, data):
    """Правка карточки: кличка, порода, ИНЖ, примечание. Причина обязательна."""
    user.require('animal.edit')
    reason = require_text(data.get('reason'), 'причину исправления')
    with writing(con, user, reason):
        old = con.execute('SELECT * FROM animal WHERE id = ?', (animal_id,)).fetchone()
        if old is None or old['record_state'] == 'merged':
            raise NotFound('Животное не найдено')
        changes = {}
        for key in ('name', 'note'):
            if key in data:
                changes[key] = text(data, key)
        if data.get('breed'):
            changes['breed_id'] = ref_id(con, 'breed', option(data, 'breed', set(n.BREEDS.values()), 'порода'))
        if data.get('inj'):
            value = n.inj(text(data, 'inj'))
            if value != old['inj']:
                if con.execute("SELECT 1 FROM animal WHERE inj = ? AND id <> ? AND record_state <> 'merged'",
                               (value, animal_id)).fetchone():
                    raise Invalid(f'ИНЖ {value} уже принадлежит другой карточке')
                changes['inj'] = value
                if old['record_state'] == 'suspect_duplicate':  # дубль снят: у карточки свой ИНЖ
                    changes['record_state'] = 'active'
                known = con.execute("SELECT id FROM animal_identifier WHERE animal_id = ? AND kind = 'INJ' AND value = ?",
                                    (animal_id, value)).fetchone()
                if not known:
                    db.insert(con, 'animal_identifier', dict(animal_id=animal_id, kind='INJ', value=value,
                              raw_value=str(data['inj']), valid_from=old['birth_date'], source='manual'))
        changes = {k: v for k, v in changes.items() if old[k] != v}
        if not changes:
            raise Invalid('Нет изменений')
        db.update(con, 'animal', animal_id, changes)
    return {'ok': True, 'changed': sorted(changes)}
