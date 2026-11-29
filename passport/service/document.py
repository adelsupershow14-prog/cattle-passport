"""Выписка из паспорта животного для ветеринарной проверки, продажи и внутреннего учёта.

Выписка — снимок на момент формирования: у неё есть номер, автор и контрольная сумма,
а сам снимок хранится неизменяемым. По номеру можно позже убедиться, что распечатка
соответствует тому, что выдала система. Это внутренний документ хозяйства: он не заменяет
государственный ветеринарный паспорт и ветеринарные сопроводительные документы.
"""
import datetime as dt
import hashlib
import json

from .. import flags, settings
from . import access
from .core import ROLES, Invalid, NotFound, rows, transaction
from .fields import option, text as text_field

PURPOSES = ('Ветеринарная проверка', 'Продажа', 'Внутренний учёт')
FARM = 'ТОО «Якорь-СК», молочно-животноводческий комплекс, СКО'
OWN = 'собственного воспроизводства'


def _relative(con, animal_id):
    if animal_id is None:
        return None
    r = con.execute("""SELECT p.animal_id, p.inv, p.inj, p.name, p.birth_date, p.breed, p.dam_id, p.sire_code,
        p.sire_name, p.origin, a.foreign_no FROM v_passport p JOIN animal a ON a.id = p.animal_id
        WHERE p.animal_id = ?""", (animal_id,)).fetchone()
    return dict(r) if r else None


def _bull(con, bull_id):
    if bull_id is None:
        return None
    r = con.execute("""SELECT b.code, b.name, r.name AS breed, b.supplier, b.country FROM bull b
        LEFT JOIN ref_item r ON r.id = b.breed_id WHERE b.id = ?""", (bull_id,)).fetchone()
    return dict(r)


def _reproduction(female, calvings, inseminations):
    """Репродуктивное состояние по записям после последнего отёла."""
    if not female:
        return None
    since = calvings[-1]['date'] if calvings else ''
    current = [i for i in inseminations if i['date'] > since]
    if not current:
        return 'осеменений после последнего отёла нет' if calvings else 'осеменений не записано'
    last = current[-1]
    if last['result'] == 'PREGNANT':
        return f"стельная по УЗИ {_human(last['check_date'])}, осеменение {_human(last['date'])}"
    if last['result'] == 'OPEN':
        return f"яловая по УЗИ {_human(last['check_date'])}"
    return f"осеменена {_human(last['date'])}, результата УЗИ нет"


def _human(date):
    return '.'.join(reversed(date.split('-'))) if date else '—'


def build(con, animal_id):
    """Все сведения выписки. Состав не зависит от роли: это документ о животном."""
    p = con.execute('SELECT * FROM v_passport WHERE animal_id = ?', (animal_id,)).fetchone()
    if p is None:
        raise NotFound('Животное не найдено')
    if p['record_state'] == 'suspect_duplicate':
        raise Invalid('Карточка отмечена как возможный дубль: сначала разберите её')
    card = con.execute('SELECT * FROM animal WHERE id = ?', (animal_id,)).fetchone()
    q = lambda sql, *args: rows(con.execute(sql, args or (animal_id,)))
    today = dt.date.today().isoformat()

    dam = _relative(con, p['dam_id'])
    if dam:
        dam['dam'] = _relative(con, dam['dam_id'])
    calvings = q('SELECT id, date, lactation_no, ease, note FROM calving WHERE dam_id = ? ORDER BY date')
    for c in calvings:
        c['calves'] = rows(con.execute("""SELECT cc.inv_raw AS inv, cc.sex, cc.weight_kg, cc.alive, a.inj
            FROM calving_calf cc LEFT JOIN animal a ON a.id = cc.calf_animal_id WHERE cc.calving_id = ?
            ORDER BY cc.seq""", (c.pop('id'),)))
    inseminations = q("""SELECT i.date, b.code AS bull_code, b.name AS bull_name, c.date AS check_date, c.result
        FROM insemination i JOIN bull b ON b.id = i.bull_id
        LEFT JOIN pregnancy_check c ON c.id = (SELECT x.id FROM pregnancy_check x WHERE x.insemination_id = i.id
            ORDER BY x.date DESC LIMIT 1)
        WHERE i.animal_id = ? ORDER BY i.date""")
    lactations = q("""SELECT c.lactation_no, c.date AS start_date, count(m.id) AS tests,
          round(avg(m.milk_kg), 1) AS avg_milk, max(m.milk_kg) AS max_milk, round(avg(m.fat_pct), 2) AS avg_fat,
          round(avg(m.protein_pct), 2) AS avg_protein, CAST(round(avg(m.scc)) AS INTEGER) AS avg_scc,
          max(m.test_date) AS last_test
        FROM calving c LEFT JOIN milk_test m ON m.calving_id = c.id WHERE c.dam_id = ? GROUP BY c.id ORDER BY c.date""")
    treatments = q("""SELECT h.date, h.raw_text AS diagnosis, t.drug, t.dose_text, t.route, t.course_days,
          t.milk_hold_until, t.vet, h.recovered_on, t.comment FROM health_case h JOIN treatment t ON t.case_id = h.id
        WHERE h.animal_id = ? ORDER BY h.date, t.id""")
    procedures = q("""SELECT date, type, product, series, result FROM vet_procedure WHERE animal_id = ?
        ORDER BY date, type""")
    # положительные результаты показываются всегда, даже если флаг снят: рядом — снятие и его основание
    positive = [x for x in procedures if x['result'] == 'POS']
    waived = [r[0] for r in con.execute("""SELECT resolution FROM dq_issue WHERE animal_id = ? AND rule = 'VT-01'
        AND status = 'waived'""", (animal_id,))]

    holds = [t['milk_hold_until'] for t in treatments if t['milk_hold_until'] and t['date'] <= today]
    until = max(holds, default=None)
    journal_hold = con.execute("""SELECT max(t.milk_hold_until) FROM dq_issue i JOIN treatment t ON t.id = i.ref
        WHERE i.animal_id = ? AND i.rule = 'VT-03' AND i.status = 'open'""", (animal_id,)).fetchone()[0]

    remarks = {}
    for r in con.execute("""SELECT rule, severity, message, status, resolution FROM dq_issue WHERE animal_id = ?
            AND status <> 'resolved' AND severity <> 'info' AND rule NOT IN ('VT-01', 'VT-03') ORDER BY rule, id""",
                         (animal_id,)):
        entry = remarks.setdefault((r['rule'], r['status']), {
            'title': flags.RULES[r['rule']][1], 'severity': r['severity'], 'status': r['status'], 'count': 0,
            'example': r['message'], 'resolution': r['resolution']})
        entry['count'] += 1
    # строки ветжурнала только с кличкой могут относиться к этому животному
    unlinked = 0
    if p['name']:
        unlinked = con.execute("""SELECT count(*) FROM v_quarantine WHERE sheet = 'Ветжурнал'
            AND norm(trim(json_extract(raw, '$."Животное"'))) = norm(?)""", (p['name'],)).fetchone()[0]

    as_of, _ = flags.reference_dates(con, settings.load(con))
    female = p['sex'] == 'F'
    return {
        'farm': FARM,
        'prepared_on': today,
        'data_as_of': as_of,
        'animal': {
            'inj': p['inj'], 'inv': p['inv'], 'name': p['name'], 'sex': p['sex'], 'birth_date': p['birth_date'],
            'breed': p['breed'], 'foreign_no': card['foreign_no'], 'restored': p['record_state'] == 'stub',
            'identifiers': q("""SELECT kind, value, valid_from, valid_to FROM animal_identifier
                WHERE animal_id = ? ORDER BY kind, id"""),
        },
        'origin': {'origin': p['origin'], 'born_here': p['origin'] == OWN, 'arrival_date': card['arrival_date'],
                   'dam': dam, 'sire': _bull(con, card['sire_bull_id'])},
        'state': {
            'status': p['status'], 'group': p['current_group'], 'disposal_date': p['disposal_date'],
            'disposal_type': p['disposal_type'], 'lactation_no': p['lactation_no'], 'last_calving': p['last_calving'],
            'reproduction': _reproduction(female, calvings, inseminations) if p['status'] == 'в стаде' else None,
        },
        'health': {
            'positive': positive, 'waived': waived,
            'hold_until': until if until and until >= today else None,
            'journal_hold_until': journal_hold if not (until and until >= today) else None,
            'open_treatments': sum(1 for t in treatments if not t['recovered_on'] and t['milk_hold_until']
                                   and t['milk_hold_until'] >= today),
            'treatments': treatments,
            'vaccinations': [x for x in procedures if x['result'] == 'NA'],
            'examinations': [x for x in procedures if x['result'] != 'NA'],
        },
        'calvings': calvings, 'inseminations': inseminations, 'lactations': lactations,
        'movements': q("""SELECT m.date, f.name AS from_group, t.name AS to_group, m.reason FROM movement m
            LEFT JOIN ref_item f ON f.id = m.from_group_id LEFT JOIN ref_item t ON t.id = m.to_group_id
            WHERE m.animal_id = ? ORDER BY m.date, m.id"""),
        'disposal': q('SELECT date, type, reason, live_weight_kg, act_no FROM disposal WHERE animal_id = ?'),
        'remarks': list(remarks.values()),
        'unlinked_vet_rows': unlinked,
    }


def _digest(body):
    return hashlib.sha256(body.encode('utf-8')).hexdigest()


def _open(con, row):
    snapshot = row['snapshot']
    return {
        'id': row['id'], 'number': row['number'], 'animal_id': row['animal_id'], 'purpose': row['purpose'],
        'recipient': row['recipient'], 'issued_at': row['issued_at'], 'issued_by': row['issued_by_name'],
        'issued_role': ROLES.get(row['issued_role'], row['issued_role']), 'checksum': row['checksum'],
        'intact': _digest(snapshot) == row['checksum'], 'content': json.loads(snapshot),
    }


def issue(con, user, animal_id, data):
    """data: purpose, recipient (необязательно)."""
    user.require('passport.issue')
    access.require_animal(con, user, animal_id)
    purpose = option(data, 'purpose', PURPOSES, 'назначение')
    recipient = text_field(data, 'recipient', 200)
    with transaction(con):
        body = json.dumps(build(con, animal_id), ensure_ascii=False, sort_keys=True)
        now = dt.datetime.now(dt.timezone.utc)
        sequence = con.execute('SELECT coalesce(max(id), 0) + 1 FROM passport_issue').fetchone()[0]
        number = f'{now.year}-{sequence:06d}'
        con.execute("""INSERT INTO passport_issue (id, number, animal_id, purpose, recipient, user_id, issued_by_name,
            issued_role, issued_at, snapshot, checksum) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (sequence, number, animal_id, purpose, recipient, user.id, user.full_name or user.login,
                     user.role, now.strftime('%Y-%m-%d %H:%M:%S'), body, _digest(body)))
    return get(con, user, sequence)


def get(con, user, document_id):
    user.require('passport.issue')
    row = con.execute('SELECT * FROM passport_issue WHERE id = ?', (document_id,)).fetchone()
    if row is None:
        raise NotFound('Выписка не найдена')
    return _open(con, row)


def listing(con, user, animal_id):
    user.require('passport.issue')
    return {'purposes': list(PURPOSES), 'items': rows(con.execute(
        """SELECT id, number, purpose, recipient, issued_at, issued_by_name AS issued_by FROM passport_issue
           WHERE animal_id = ? ORDER BY id DESC LIMIT 50""", (animal_id,)))}
