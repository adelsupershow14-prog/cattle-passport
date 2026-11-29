"""Импорт книги Excel: staging → нормализация → сопоставление → запись.

Всё выполняется в одной транзакции. Без commit=True она откатывается (предпросмотр).
Каждая строка файла получает ровно один статус — ни одна не пропадает молча.
"""
import datetime as dt
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from . import db, flags, settings, xlsx
from . import normalize as n

# лист -> обязательные колонки
SHEETS = {
    'Быки': ['Код', 'Кличка', 'Порода', 'Поставщик', 'Страна'],
    'Реестр': ['Инв. №', 'ИНЖ', 'Кличка', 'Пол', 'Порода', 'Дата рождения', 'Мать', 'Отец', 'Происхождение',
               'Номер страны происхождения', 'Дата поступления', 'Группа', 'Статус', 'Примечание'],
    'Отёлы': ['Дата отёла', 'Инв. № коровы', '№ лактации', 'Ход отёла', 'Пол телёнка', 'Вес телёнка, кг',
              'Инв. № телёнка', 'Примечание'],
    'Выбытие': ['Дата', 'ИНЖ', 'Инв. №', 'Вид выбытия', 'Причина', 'Живой вес, кг', 'Акт №'],
    'Осеменения': ['Дата', 'Инв. №', 'Бык', 'Семя с заданным полом', 'Техник', 'Как выявили готовность',
                   'Дата УЗИ', 'Результат УЗИ'],
    'Контрольные дойки': ['Animal ID', 'Test date', 'Milk (kg)', 'Fat (%)', 'Protein (%)', 'SCC (x1000/ml)', 'DIM'],
    'Ветжурнал': ['Дата', 'Животное', 'Диагноз', 'Препарат', 'Доза', 'Способ введения', 'Курс, дн.',
                  'Ожидание по молоку, дн.', 'Ветврач'],
    'Ветмероприятия': ['Дата', 'ИНЖ', 'Мероприятие', 'Препарат / метод', 'Серия', 'Результат'],
    'Перемещения': ['Дата', 'Инв. №', 'Откуда', 'Куда', 'Основание'],
}
CONFIRMED = "('active','stub')"
RANK = ['merged', 'unchanged', 'inserted', 'updated', 'conflict']
MIN_DAM_AGE_DAYS = 450
CALF_DISPOSAL_DAYS = 200


def shift(date, days):
    return (dt.date.fromisoformat(date) + dt.timedelta(days=days)).isoformat()


def worst(*statuses):
    return max(statuses, key=RANK.index)


class BookError(ValueError):
    """Файл не похож на ожидаемую книгу."""


class Cancelled(Exception):
    """Запись отменена или исправлена вручную: из файла не восстанавливается."""


class Row:
    def __init__(self, sheet, no, data, row_id, row_hash=None):
        self.sheet, self.no, self.d, self.id, self.hash = sheet, no, data, row_id, row_hash
        self.status, self.message, self.warnings, self.animal_id = None, None, [], None

    def done(self, status, animal_id=None, message=None):
        self.status, self.animal_id, self.message = status, animal_id, message or self.message


class Importer:
    def __init__(self, con, rows, source='import'):
        self.con, self.rows, self.source = con, rows, source
        self.cfg = settings.load(con)
        self.refs = {}
        self.forced = None  # животное, назначенное специалистом при разборе карантина

    def q(self, sql, *args):
        return self.con.execute(sql, args).fetchall()

    def one(self, sql, *args):
        return self.con.execute(sql, args).fetchone()

    def src(self, row):
        return {'source': self.source, 'import_row_id': row.id}

    def upsert(self, row, table, key, values):
        rid, status = db.upsert(self.con, table, key, values, self.src(row))
        if status == 'blocked':
            raise Cancelled('запись отменена или исправлена вручную: из файла не восстанавливается')
        # Запись уже создана другой строкой этого же файла?
        if status in ('unchanged', 'updated') and self.one(
                f"""SELECT 1 FROM {table} t JOIN import_row r ON r.id = t.import_row_id
                    JOIN import_row cur ON cur.id = ? AND cur.batch_id = r.batch_id
                    WHERE t.id = ? AND r.id <> cur.id""", row.id, rid):
            if status == 'updated':
                raise n.Bad(f'в файле две разные строки с одним ключом ({table})')
            status = 'merged'
        return rid, status

    def ref(self, kind, name, alias=None):
        if name is None:
            return None
        if (kind, name) not in self.refs:
            self.con.execute('INSERT OR IGNORE INTO ref_item (kind, name) VALUES (?, ?)', (kind, name))
            self.refs[kind, name] = self.one('SELECT id FROM ref_item WHERE kind = ? AND name = ?', kind, name)[0]
        if alias is not None:
            self.con.execute('INSERT OR IGNORE INTO ref_alias VALUES (?, ?, ?)', (kind, str(alias), self.refs[kind, name]))
        return self.refs[kind, name]

    def lookup(self, kind, value, table):
        return self.ref(kind, n.choose(value, table, kind), alias=value)

    def each(self, sheet, handler, rows=None):
        """Обработать строки листа; ошибка в строке — карантин, без частичной записи."""
        for row in self.rows[sheet] if rows is None else rows:
            if row.status:
                continue
            self.con.execute('SAVEPOINT r')
            try:
                self.forced = self.decided(row)
                handler(row)
                self.con.execute('RELEASE r')
            except Cancelled as e:
                self.con.execute('ROLLBACK TO r')
                self.con.execute('RELEASE r')
                self.refs.clear()
                row.done('conflict', message=str(e))
            except (n.Bad, db.sqlite3.IntegrityError) as e:
                self.con.execute('ROLLBACK TO r')
                self.con.execute('RELEASE r')
                self.refs.clear()
                row.done('quarantine', message=str(e))

    # ---------- сопоставление ----------

    def decided(self, row):
        """Сохранённая ручная привязка этой строки (действует и при повторном импорте)."""
        if row.hash is None:
            return None
        found = self.one("""SELECT action, animal_ref FROM decision WHERE target_type = 'quarantine'
            AND target_key = ? ORDER BY id DESC LIMIT 1""", f'{row.sheet}:{row.hash}')
        if not found or found['action'] != 'link':
            return None
        ref = json.loads(found['animal_ref'])
        if ref.get('inj'):
            return self.by_inj(ref['inj'])
        return self.one("""SELECT a.* FROM animal a JOIN animal_identifier i ON i.animal_id = a.id AND i.kind = 'INV'
            WHERE i.value = ? AND a.birth_date = ? AND a.record_state <> 'merged'""",
                        ref.get('inv'), ref.get('birth_date'))

    def by_inj(self, value):
        return self.one(f"""SELECT * FROM animal WHERE inj = ? AND record_state <> 'merged'
            ORDER BY record_state IN {CONFIRMED} DESC, id LIMIT 1""", value)

    def by_inv(self, inv, date, extra='', *args):
        return self.q(f"""SELECT a.* FROM animal_identifier i JOIN animal a ON a.id = i.animal_id
            WHERE i.kind = 'INV' AND i.value = ? AND a.record_state <> 'merged' AND a.birth_date <= ?
              AND (i.valid_to IS NULL OR i.valid_to >= ?) {extra}""", inv, date, date, *args)

    def resolve(self, row, inv, date, extra='', *args):
        """Животное по инв. № на дату. Неоднозначность не угадываем."""
        if self.forced:
            return self.forced
        found = self.by_inv(inv, date, extra, *args)
        sure = [a for a in found if a['record_state'] in ('active', 'stub')]
        if len(sure) == 1:
            return sure[0]
        if not sure and len(found) == 1:
            row.warnings.append('suspect_card')
            return found[0]
        if found:
            raise n.Bad(f'инв. № {inv} на {date}: несколько животных ({len(found)})')
        raise n.Bad(f'инв. № {inv} на {date}: животное не найдено')

    def identifier(self, row, animal_id, kind, value, raw, valid_from):
        if value is None:
            return
        if not self.one('SELECT 1 FROM animal_identifier WHERE animal_id = ? AND kind = ? AND value = ?',
                        animal_id, kind, value):
            gone = self.one('SELECT date FROM disposal WHERE animal_id = ? AND voided_at IS NULL', animal_id)
            db.insert(self.con, 'animal_identifier', dict(
                animal_id=animal_id, kind=kind, value=value, raw_value=None if raw is None else str(raw),
                valid_from=valid_from, valid_to=gone[0] if gone else None, **self.src(row)))

    # ---------- листы ----------

    def bull(self, row):
        d = row.d
        if not d['Код']:
            raise n.Bad('нет кода быка')
        code = str(d['Код']).strip()
        bid, status = db.upsert(self.con, 'bull', {'code': code}, dict(
            name=d['Кличка'], breed_id=self.lookup('breed', d['Порода'], n.BREEDS),
            supplier=d['Поставщик'], country=d['Страна']))
        name = d['Кличка'] or ''
        for alias in {code, name, f'{name} {code}', f'{name} ({code})'} - {''}:
            self.con.execute('INSERT OR IGNORE INTO bull_alias VALUES (?, ?)', (n.key(alias), bid))
        row.done(status)

    def bull_id(self, value):
        if value is None:
            return None
        found = self.one('SELECT bull_id FROM bull_alias WHERE alias = ?', n.key(value))
        if not found:
            raise n.Bad(f'неизвестный бык: {value!r}')
        return found[0]

    def registry(self):
        parsed = []

        def parse(row):
            d = row.d
            p = dict(inv=n.inv(d['Инв. №']), inj=n.inj(d['ИНЖ']), dob=n.date(d['Дата рождения']))
            if p['inv'] is None:
                raise n.Bad('нет инв. №')
            parsed.append((row, p))
        self.each('Реестр', parse)
        # карточки без пометки считаются основными, с пометкой — кандидатами в копии
        parsed.sort(key=lambda x: (x[0].d['Примечание'] is not None, x[0].no))
        seen = {}
        for row, p in parsed:
            content = json.dumps({k: str(v) for k, v in row.d.items() if k != 'Примечание'}, sort_keys=True)
            same = (p['inj'], p['inv'], p['dob'])
            if same in seen:
                first_content, first_id = seen[same]
                if content == first_content:
                    row.done('merged', first_id, 'полный повтор карточки')
                else:
                    row.done('quarantine', message='тот же ИНЖ, номер и дата рождения, но другие данные')
                row.warnings.append('duplicate_card')
                continue
            self.each('Реестр', lambda r: self.card(r, p), rows=[row])
            if row.animal_id:
                seen[same] = (content, row.animal_id)
        return parsed

    def card(self, row, p):
        d, inv, inj, dob = row.d, p['inv'], p['inj'], p['dob']
        sex = n.choose(d['Пол'], n.SEX, 'пол')
        values = dict(
            sex=sex, birth_date=dob, name=d['Кличка'], breed_id=self.lookup('breed', d['Порода'], n.BREEDS),
            origin=d['Происхождение'], foreign_no=d['Номер страны происхождения'],
            arrival_date=n.date(d['Дата поступления'], required=False),
            sire_bull_id=self.bull_id(d['Отец']), src_status=d['Статус'],
            src_group_id=None if d['Группа'] is None else self.lookup('group', d['Группа'], n.GROUPS),
            note=d['Примечание'])
        mine = """SELECT a.* FROM animal a JOIN animal_identifier i ON i.animal_id = a.id AND i.kind = 'INV'
                  WHERE i.value = ? AND """
        old = (self.one(mine + 'a.inj IS ? AND a.birth_date = ?', inv, inj, dob)
               or self.one(mine + 'a.birth_date = ?', inv, dob)
               or self.one(mine + "a.record_state = 'stub' AND abs(julianday(a.birth_date) - julianday(?)) <= 3", inv, dob))
        if old:
            if inj:
                values['inj'] = inj
            if old['record_state'] == 'stub':
                values['record_state'] = 'active'
            aid, status = self.upsert(row, 'animal', {'id': old['id']}, values)
        else:
            state = 'active'
            if inj and self.by_inj(inj):
                state = 'suspect_duplicate'
                row.warnings.append('duplicate_inj')
            aid = db.insert(self.con, 'animal', dict(inj=inj, record_state=state, **values, **self.src(row)))
            status = 'inserted'
        self.identifier(row, aid, 'INV', inv, d['Инв. №'], dob)
        self.identifier(row, aid, 'INJ', inj, d['ИНЖ'], dob)
        self.identifier(row, aid, 'FOREIGN', d['Номер страны происхождения'], d['Номер страны происхождения'], dob)
        row.done(status, aid)

    def dams(self, parsed):
        """Мать из реестра — после того как созданы все карточки."""
        for row, _ in parsed:
            v = row.d['Мать']
            if v is None or row.animal_id is None or row.status == 'merged':
                continue
            child = self.one('SELECT * FROM animal WHERE id = ?', row.animal_id)
            latest_birth = shift(child['birth_date'], -MIN_DAM_AGE_DAYS)
            try:
                if re.fullmatch(r'\d+', str(v).strip()):
                    found = self.by_inv(n.inv(v), child['birth_date'], "AND a.sex = 'F' AND a.birth_date <= ?", latest_birth)
                else:
                    found = self.q("SELECT * FROM animal WHERE inj = ? AND sex = 'F' AND birth_date <= ?", n.inj(v), latest_birth)
            except n.Bad:
                found = []
            sure = [a for a in found if a['record_state'] in ('active', 'stub')]
            if len(sure) != 1:
                row.warnings.append('dam_unresolved')
                continue
            _, status = self.upsert(row, 'animal', {'id': child['id']}, {'dam_id': sure[0]['id']})
            if row.status == 'unchanged' or status == 'conflict':
                row.status = status

    def calvings(self):
        groups = defaultdict(list)

        def parse(row):
            date = n.date(row.d['Дата отёла'])
            dam = self.resolve(row, n.inv(row.d['Инв. № коровы']), date, "AND a.sex = 'F' AND a.birth_date <= ?",
                               shift(date, -MIN_DAM_AGE_DAYS))
            groups[date, dam['id']].append(row)
        self.each('Отёлы', parse)
        for (date, dam_id), rows in sorted(groups.items()):  # строки двойни — один отёл
            rows.sort(key=lambda r: (str(r.d['Инв. № телёнка']), str(r.d['Пол телёнка']), r.no))
            if len({r.d['№ лактации'] for r in rows}) > 1:
                rows[0].warnings.append('twin_lactation_differs')
            for seq, row in enumerate(rows, 1):
                self.each('Отёлы', lambda r: self.calf(r, date, dam_id, rows, seq), rows=[row])

    def calf(self, row, date, dam_id, siblings, seq):
        d = row.d
        note = ' '.join(str(r.d['Примечание'] or '') for r in siblings)
        numbers = [x for x in (n.integer(r.d['№ лактации']) for r in siblings) if x is not None]
        cid, s1 = self.upsert(siblings[0], 'calving', {'dam_id': dam_id, 'date': date}, dict(
            lactation_no=max(numbers) if numbers else None, ease=siblings[0].d['Ход отёла'],
            retained_placenta=int('задерж' in note),
            note='; '.join(sorted({str(r.d['Примечание']) for r in siblings if r.d['Примечание']})) or None))
        inv = n.inv(d['Инв. № телёнка'])
        sex = n.choose(d['Пол телёнка'], n.CALF_SEX, 'пол телёнка')
        alive = 'не выжил' not in str(d['Примечание'] or '')
        calf_id, s2 = None, 'unchanged'
        if inv:
            found = self.q(f"""SELECT a.id FROM animal a JOIN animal_identifier i ON i.animal_id = a.id AND i.kind = 'INV'
                WHERE i.value = ? AND a.record_state IN {CONFIRMED}
                  AND abs(julianday(a.birth_date) - julianday(?)) <= 3""", inv, date)
            if len(found) > 1:
                raise n.Bad(f'телёнок {inv}: несколько подходящих карточек')
            if found:
                calf_id = found[0][0]
            else:
                calf_id = db.insert(self.con, 'animal', dict(sex=sex, birth_date=date, dam_id=dam_id, record_state='stub',
                    origin='собственного воспроизводства', source='derived', import_row_id=row.id))
                self.identifier(row, calf_id, 'INV', inv, d['Инв. № телёнка'], date)
                row.warnings.append('stub_created')
                s2 = 'inserted'
        _, s3 = self.upsert(row, 'calving_calf', {'calving_id': cid, 'seq': seq}, dict(
            calf_animal_id=calf_id, inv_raw=inv, sex=sex, weight_kg=n.number(d['Вес телёнка, кг']),
            alive=int(alive), lactation_no_src=n.integer(d['№ лактации'])))
        row.done(worst(s1, s2, s3), dam_id)

    def disposals(self, final):
        """final=False: только по известному ИНЖ (закрывает периоды номеров до разбора отёлов).
        final=True: остальные, включая восстановление ИНЖ телят-заглушек."""
        def handle(row):
            d = row.d
            date, inj, inv = n.date(d['Дата']), n.inj(d['ИНЖ']), n.inv(d['Инв. №'])
            animal = self.forced or (self.by_inj(inj) if inj else None)
            if animal is None and not final:
                return
            if animal is None and inj:
                found = self.by_inv(inv, date, "AND a.record_state = 'stub' AND a.inj IS NULL AND a.birth_date >= ?",
                                    shift(date, -CALF_DISPOSAL_DAYS))
                if len(found) != 1:
                    raise n.Bad(f'ИНЖ {inj} не найден, телёнок с № {inv} не определён (кандидатов: {len(found)})')
                animal = found[0]
                db.update(self.con, 'animal', animal['id'], {'inj': inj})
                self.identifier(row, animal['id'], 'INJ', inj, d['ИНЖ'], animal['birth_date'])
                row.warnings.append('inj_restored')
            elif animal is None:
                animal = self.resolve(row, inv, date)
            aid = animal['id']
            if not self.one("SELECT 1 FROM animal_identifier WHERE animal_id = ? AND kind = 'INV' AND value = ?", aid, inv):
                row.warnings.append('inj_inv_mismatch')
            if not d['Акт №']:
                raise n.Bad('нет номера акта')
            _, status = self.upsert(row, 'disposal', {'act_no': str(d['Акт №'])}, dict(
                animal_id=aid, date=date, type=d['Вид выбытия'], reason=d['Причина'],
                live_weight_kg=n.number(d['Живой вес, кг'])))
            if status != 'conflict':
                for i in self.q('SELECT id, valid_to FROM animal_identifier WHERE animal_id = ?', aid):
                    if i['valid_to'] != date and not db.edited_by_hand(self.con, 'animal_identifier', i['id']):
                        db.update(self.con, 'animal_identifier', i['id'], {'valid_to': date})
            row.done(status, aid)
        self.each('Выбытие', handle)

    def insemination(self, row):
        d = row.d
        date = n.date(d['Дата'])
        a = self.resolve(row, n.inv(d['Инв. №']), date, "AND a.sex = 'F'")
        bull = self.bull_id(d['Бык'])
        if bull is None:
            raise n.Bad('не указан бык')
        iid, status = self.upsert(row, 'insemination', {'animal_id': a['id'], 'date': date}, dict(
            bull_id=bull, sexed=int(d['Семя с заданным полом'] is not None and n.key(d['Семя с заданным полом']) == 'да'),
            technician=d['Техник'], heat_method=d['Как выявили готовность']))
        uzi = n.date(d['Дата УЗИ'], required=False)
        if (uzi is None) != (d['Результат УЗИ'] is None):
            row.warnings.append('uzi_incomplete')
        elif uzi:
            if uzi <= date:
                raise n.Bad('УЗИ не позже даты осеменения')
            _, s = self.upsert(row, 'pregnancy_check', {'insemination_id': iid, 'date': uzi},
                               {'result': n.choose(d['Результат УЗИ'], n.PREG, 'результат УЗИ')})
            status = worst(status, s)
        row.done(status, a['id'])

    def milk(self, row):
        d = row.d
        date = n.date(d['Test date'])
        a = self.resolve(row, n.inv(d['Animal ID']), date, "AND a.sex = 'F'")
        kg = n.number(d['Milk (kg)'])
        if kg is not None and settings.milk_value(kg, self.cfg) is None:  # похоже на код сбоя
            row.warnings.append('milk_suspect')
            kg = None
        calving = self.one('SELECT id FROM calving WHERE dam_id = ? AND date <= ? ORDER BY date DESC LIMIT 1', a['id'], date)
        _, status = self.upsert(row, 'milk_test', {'animal_id': a['id'], 'test_date': date}, dict(
            calving_id=calving[0] if calving else None, milk_kg=kg,
            milk_raw=None if d['Milk (kg)'] is None else str(d['Milk (kg)']),
            fat_pct=n.number(d['Fat (%)']), protein_pct=n.number(d['Protein (%)']),
            scc=n.integer(d['SCC (x1000/ml)']), dim_src=n.integer(d['DIM'])))
        row.done(status, a['id'])

    def health(self, row):
        d = row.d
        date = n.date(d['Дата'])
        who = str(d['Животное'] or '').strip()
        m = re.match(r'(\d+)\b\s*(.*)$', who)
        if not m and not self.forced:
            names = self.q("""SELECT DISTINCT i.value FROM animal a JOIN animal_identifier i ON i.animal_id = a.id AND i.kind = 'INV'
                WHERE a.name = ? AND a.birth_date <= ? AND (i.valid_to IS NULL OR i.valid_to >= ?)""", who, date, date)
            raise n.Bad(f'только кличка {who!r}; кандидаты инв. №: {", ".join(r[0] for r in names) or "нет"}')
        a = self.forced or self.resolve(row, m.group(1), date)
        if not self.forced and m.group(2) and n.key(m.group(2)) != n.key(a['name'] or ''):
            row.warnings.append('name_mismatch')
        raw = str(d['Диагноз'] or '').strip()
        quarter = re.search(r'\((\S+) четв\.\)', raw)
        diagnosis = n.choose(re.sub(r'\s*\(\S+ четв\.\)', '', raw) or None, n.DIAGNOSES, 'диагноз')
        cid, s1 = self.upsert(row, 'health_case', {'animal_id': a['id'], 'date': date, 'raw_text': raw}, dict(
            diagnosis_id=self.ref('diagnosis', diagnosis, alias=raw), udder_quarter=quarter and quarter.group(1)))
        if not d['Препарат']:
            raise n.Bad('не указан препарат')
        course, hold = n.integer(d['Курс, дн.']), n.integer(d['Ожидание по молоку, дн.'])
        until = settings.milk_hold_until(date, course, hold, self.cfg)
        _, s2 = self.upsert(row, 'treatment', {'case_id': cid, 'drug': d['Препарат']}, dict(
            dose_text=None if d['Доза'] is None else str(d['Доза']), route=d['Способ введения'],
            course_days=course, milk_hold_days=hold, milk_hold_until=until, vet=d['Ветврач']))
        row.done(worst(s1, s2), a['id'])

    def procedure(self, row):
        d = row.d
        date, inj = n.date(d['Дата']), n.inj(d['ИНЖ'])
        a = self.forced or (self.by_inj(inj) if inj else None)
        if a is None:
            raise n.Bad(f'ИНЖ {inj} не найден')
        raw = d['Результат']
        result = 'NA' if raw is None else n.choose(raw, n.VET_RESULT, 'результат')
        if not d['Мероприятие']:
            raise n.Bad('не указано мероприятие')
        _, status = self.upsert(row, 'vet_procedure', {'animal_id': a['id'], 'date': date, 'type': d['Мероприятие']}, dict(
            product=d['Препарат / метод'], series=None if d['Серия'] is None else str(d['Серия']),
            result=result, result_raw=None if raw is None else str(raw)))
        row.done(status, a['id'])

    def movement(self, row):
        d = row.d
        date = n.date(d['Дата'])
        a = self.resolve(row, n.inv(d['Инв. №']), date)
        src, dst = (None if d[k] is None else self.lookup('group', d[k], n.GROUPS) for k in ('Откуда', 'Куда'))
        if src is None and dst is None:
            raise n.Bad('не указаны обе группы')
        hospital = self.ref('group', 'Госпиталь')
        kind = ('hospital_in' if dst == hospital else 'hospital_out' if src == hospital
                else 'entry' if src is None else 'transfer')
        _, status = self.upsert(row, 'movement',
                                {'animal_id': a['id'], 'date': date, 'from_group_id': src, 'to_group_id': dst},
                                {'reason': d['Основание'], 'kind': kind})
        row.done(status, a['id'])

    def run(self):
        self.each('Быки', self.bull)
        parsed = self.registry()
        self.disposals(final=False)
        self.dams(parsed)
        self.calvings()
        self.disposals(final=True)
        for sheet, handler in (('Осеменения', self.insemination), ('Контрольные дойки', self.milk),
                               ('Ветжурнал', self.health), ('Ветмероприятия', self.procedure),
                               ('Перемещения', self.movement)):
            self.each(sheet, handler)


def check_book(book):
    for sheet, columns in SHEETS.items():
        if sheet not in book:
            raise BookError(f'В файле нет листа «{sheet}»')
        if book[sheet]:
            missing = [c for c in columns if c not in book[sheet][0][1]]
            if missing:
                raise BookError(f'Лист «{sheet}»: нет колонок {", ".join(missing)}')


def run_import(con, book, file_name, sha256, login='import', commit=False):
    """Возвращает отчёт: статусы по листам, причины карантина, итоги флагов."""
    check_book(book)
    con.execute('BEGIN IMMEDIATE')
    try:
        user = db.ensure_user(con, login, 'admin')
        batch = db.insert(con, 'import_batch', {'file_name': file_name, 'sha256': sha256, 'user_id': user})
        rows = {}
        for sheet in SHEETS:
            rows[sheet] = []
            for no, data in book[sheet]:
                raw = json.dumps(data, ensure_ascii=False, default=str)
                rid = db.insert(con, 'import_row', dict(batch_id=batch, sheet=sheet, row_no=no, raw=raw,
                                                        row_hash=hashlib.sha256(raw.encode()).hexdigest()))
                rows[sheet].append(Row(sheet, no, data, rid, hashlib.sha256(raw.encode()).hexdigest()))
        with db.acting(con, user, 'import', batch_id=batch):
            Importer(con, rows).run()
        report = {'batch': batch, 'committed': commit, 'sheets': {}, 'quarantine': [], 'warnings': Counter()}
        for sheet, items in rows.items():
            for r in items:
                r.status = r.status or 'quarantine'
                if r.status == 'conflict' and not r.message:
                    r.message = 'запись исправлена вручную: значения из файла не применены'
                con.execute('UPDATE import_row SET status = ?, message = ?, warnings = ?, animal_id = ? WHERE id = ?',
                            (r.status, r.message, ','.join(r.warnings) or None, r.animal_id, r.id))
                report['warnings'].update(f'{sheet}: {w}' for w in r.warnings)
                if r.status in ('quarantine', 'conflict'):
                    report['quarantine'].append((sheet, r.no, r.status, r.message))
            counts = Counter(r.status for r in items)
            assert sum(counts.values()) == len(book[sheet])
            report['sheets'][sheet] = {'rows': len(items), **counts}
        report['flags'] = flags.refresh(con)
        con.execute('COMMIT' if commit else 'ROLLBACK')
        return report
    except BaseException:
        con.execute('ROLLBACK')
        raise


def import_file(con, path, **kw):
    data = Path(path).read_bytes()
    return run_import(con, xlsx.read(path), Path(path).name, hashlib.sha256(data).hexdigest(), **kw)
