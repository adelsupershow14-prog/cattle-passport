"""Разбор надиктованной (или набранной) фразы в поля «Быстрого внесения».

Только чтение: функция ничего не записывает. Она подсказывает, какое животное и какой сценарий
имелись в виду и чем заполнить форму; сохраняет человек обычной кнопкой через fast.save.
Правила простые (ключевые слова), без внешних сервисов. Сценарии, закрытые роли, не подставляются.
"""
import datetime as dt
import re

from .. import normalize as n
from . import access, fast
from .core import Forbidden, Invalid, as_id, rows

MAX_TEXT = 500
HERD = "p.status = 'в стаде' AND p.record_state IN ('active','stub')"
ROLE_OF = {'health': 'ветврач', 'recovery': 'ветврач', 'vet_procedure': 'ветврач', 'insemination': 'зоотехник',
           'pregnancy_check': 'зоотехник', 'movement': 'зоотехник', 'calving': 'оператор', 'milk_test': 'оператор'}
NAMES = {**fast.TITLES, 'health': 'Заболевание / Лечение', 'recovery': 'Выздоровление',
         'vet_procedure': 'Вакцинация / Исследование', 'insemination': 'Осеменение',
         'pregnancy_check': 'Результат УЗИ', 'movement': 'Перевод между группами', 'calving': 'Отёл',
         'milk_test': 'Контрольная дойка'}

# ---------- числа словами ----------

_UNITS = ('ноль', 'один одна одно одну', 'два две', 'три', 'четыре', 'пять', 'шесть', 'семь', 'восемь', 'девять')
_TEENS = ('десять одиннадцать двенадцать тринадцать четырнадцать пятнадцать шестнадцать семнадцать '
          'восемнадцать девятнадцать').split()
_TENS = 'двадцать тридцать сорок пятьдесят шестьдесят семьдесят восемьдесят девяносто'.split()
_HUNDREDS = 'сто двести триста четыреста пятьсот шестьсот семьсот восемьсот девятьсот'.split()
NUMBERS = {word: (value, 1) for value, words in enumerate(_UNITS) for word in words.split()}
NUMBERS.update({word: (10 + i, 0) for i, word in enumerate(_TEENS)})  # после «-надцать» ничего не прибавляется
NUMBERS.update({word: (20 + 10 * i, 2) for i, word in enumerate(_TENS)})
NUMBERS.update({word: (100 * (i + 1), 3) for i, word in enumerate(_HUNDREDS)})
NUMBERS.update({word: (1000, 4) for word in ('тысяча', 'тысячи', 'тысяч', 'тысячу')})


def digits(words):
    """Заменить числа словами на цифры: «тысяча пятьдесят пять» -> «1055»."""
    out, total, rank = [], None, 0
    for word in words:
        if word not in NUMBERS:
            if total is not None:
                out.append(str(total))
                total = None
            out.append(word)
            continue
        value, order = NUMBERS[word]
        if total is None:
            total, rank = value, order
        elif order == 4 and total < 1000:
            total, rank = max(total, 1) * 1000, 4
        elif max(order, 1) < rank:  # младший разряд продолжает число
            total, rank = total + value, order
        else:
            out.append(str(total))
            total, rank = value, order
    if total is not None:
        out.append(str(total))
    return out


def clean(text):
    """Нижний регистр без знаков препинания; дроби и номера сохраняются."""
    text = text.lower().replace('ё', 'е')
    text = re.sub(r'(?<=\d)\s*[,.]\s*(?=\d)', '.', text)
    text = re.sub(r'[^0-9a-zа-яәғқңөұүһі.%\- ]+', ' ', text)
    text = re.sub(r'(?<!\d)\.|\.(?!\d)', ' ', text)
    text = ' '.join(digits(text.split()))
    text = re.sub(r'\b(\d+) (?:запятая|точка|целых и|целых) (\d+)\b', r'\1.\2', text)
    return re.sub(r'\b(\d+) с половиной\b', r'\1.5', text)


# ---------- животное ----------

_KEYWORD = r'(?:коров\w*|телк[ауи]|животн\w*|нетел\w*|бирк\w*|инвентарн\w*|инв|номер\w*|№)'
_UNIT_AFTER = r'(?!\s*(?:дн|ден|сут|лит|л\b|кг|килограм|процент|раз|\.))'


def animal_reference(t):
    """(вид: INJ | INV | NAME | None, список вариантов значения)."""
    found = re.search(r'\b(?:инж|kzt|кзт)\s*(?:(?:kzt|кзт|kz|кз|т|t)\s*)?((?:\d[ -]?){9,})', t)
    if found:
        return 'INJ', ['KZT' + re.sub(r'\D', '', found[1])[-9:]]
    t = re.sub(r'\bсери\w*(?: номер\w*)? \S+', ' ', t)  # «серия номер 12» — не животное
    found = (re.match(r'(\d{2,6})\b' + _UNIT_AFTER, t)
             or re.search(r'\b' + _KEYWORD + r'(?: номер\w*)? (\d+)', t)
             or re.search(r'\b(?:переве[дс]\w*|перемест\w*) (\d{3,6})\b', t))
    if found:
        number = found[1]
        tail = re.match(r' (\d+)\b' + _UNIT_AFTER, t[found.end():])
        if len(number) < 3 and tail:  # «десять пятьдесят пять» — один номер
            number += tail[1]
        return 'INV', [number]
    words = re.findall(r'\b(?:коров\w*|телк[ауи]|кличк\w*) ([a-zа-яәғқңөұүһі]{3,})', t)
    words += t.split()[:1]
    variants = []
    for word in words:
        variants.append(word)
        for ending, base in (('у', 'а'), ('ю', 'я'), ('ы', 'а'), ('е', 'а'), ('ой', 'а')):
            if word.endswith(ending):
                variants.append(word[:-len(ending)] + base)
    return ('NAME', list(dict.fromkeys(variants))) if variants else (None, [])


def find_animals(con, user, kind, values):
    if not kind:
        return []
    scope, args = access.scope(user)
    column = {'INJ': 'p.inj = ?', 'INV': 'p.inv = ?', 'NAME': 'norm(p.name) = norm(?)'}[kind]
    condition = ' OR '.join([column] * len(values))
    return rows(con.execute(f"""SELECT p.animal_id, p.inv, p.inj, p.name, p.sex, p.current_group FROM v_passport p
        WHERE {HERD} AND {scope} AND ({condition}) ORDER BY CAST(p.inv AS INTEGER) LIMIT 8""", [*args, *values]))


# ---------- действие ----------

DIAGNOSES = (  # от частного к общему
    ('Прерывание стельности', r'прерывани\w* стельности|аборт'),
    ('Задержание последа', r'задержани\w* послед|послед не отошел|задержал\w* послед'),
    ('Кетоз субклинический', r'субклиническ\w* кетоз|кетоз\w* субклиническ'),
    ('Кетоз', r'кетоз'), ('Мастит', r'мастит'), ('Эндометрит', r'эндометрит'),
    ('Язва подошвы', r'язв\w* подошв'), ('Болезнь Мортелларо', r'мортеллар|мортелар'),
    ('Пододерматит', r'пододерматит'), ('Ламинит', r'ламинит'), ('Гипокальциемия', r'гипокальциеми'),
    ('Родильный парез', r'родильн\w* парез|\bпарез'), ('Хромота', r'хромот|хрома(?:ет|я)'),
)
INTENTS = (  # порядок — от более определённого действия
    ('recovery', r'выздоров|поправил|вылечил|закрыть (?:лечение|случай)|лечение (?:окончено|закончено|завершено)'),
    ('pregnancy_check', r'\bузи\b|стельн|ялов'),
    ('insemination', r'осемен'),
    ('movement', r'перевест|перевед|перевел|\bперевод|перемест|перегна|\bв группу|отправ\w* в\b'),
    ('calving', r'\bотел\w*|растел|\bтелил|\bродил[аи]?\b'),
    ('vet_procedure', r'вакцин|привив|привит|исследован|анализ|\bпроб[ауы]\b|туберкулин|лейкоз|бруцелл'),
    ('health', '|'.join(p for _, p in DIAGNOSES) + r'|лечени|лечим|лечить|заболе|болеет|диагноз|препарат'),
    ('milk_test', r'\bудо[йяю]|\bнадо[йия]|надоил|дойк|\bлитр'),
)
# слова, которые сопровождают действие и сами по себе вторым действием не являются
COMPANIONS = {'recovery': {'health', 'milk_test'}, 'pregnancy_check': {'insemination'}, 'vet_procedure': set(),
              'calving': set()}


def intents(t):
    plain = re.sub(DIAGNOSES[0][1], ' диагноз ', t)  # «прерывание стельности» — не УЗИ
    found = [key for key, pattern in INTENTS if re.search(pattern, plain if key == 'pregnancy_check' else t)]
    hidden = set()
    for key in found:
        hidden |= COMPANIONS.get(key, set())
    if 'calving' in found and re.search(DIAGNOSES[1][1], t) and not re.search(r'препарат|лечени|лечим', t):
        hidden.add('health')  # задержание последа — отметка отёла
    return [k for k in found if k not in hidden]


# ---------- отрицания и неоднозначные числа ----------

# слова самого действия или диагноза; «стельная» сюда не входит: «не стельная» — это результат УЗИ
_ACTIONS = (r'(?:выздоров|поправ|вылеч|закры|закончен|окончен|завершен|перевод|перевест|перевед|перевел|перемест|перегна|'
            r'осемен|отел|телил|растел|родил|вакцин|привив|привит|прививал|исследов|анализ|проб[ауы]|туберкулин|узи|доил|'
            r'доен|дойк|удо[йяю]|надо[йия]|лечени|лечим|лечить|лечил|' + '|'.join(p for _, p in DIAGNOSES) + r')\w*')
# «не переводить», «еще не выздоровела», «нет мастита», «без отела», «не надо переводить»
_NEGATION_BEFORE = (r'\b(?:не|нет|без|ни)(?: (?:надо|нужно|стоит|будем|буду|будет|был\w*|смогли|удалось|еще|пока|у нее|'
                    r'признак\w*|подозрени\w*(?: на)?))* (?:' + _ACTIONS + ')')
# «мастита нет», «переводить в сухостой не надо», «отела не было», «диагноз не подтвердился»
_NEGATION_AFTER = (r'\b(?:' + _ACTIONS + r')(?: (?!ожидани|ограничени|молок|стельн)[\w/%.-]+){0,3}? '
                   r'(?:не (?:делал\w*|проводил\w*|проведен\w*|сделан\w*|был\w*|надо|нужн\w*|стоит|будем|подтверд\w*|'
                   r'переводи\w*)|нет\b|исключен\w*|отменя\w*|отменен\w*)')


def negation(t):
    """Отрицаемая часть фразы или None. «Без ожидания», «молоко не сдавать», «не стельная» отрицанием действия не являются."""
    found = re.search(_NEGATION_BEFORE, t) or re.search(_NEGATION_AFTER, t)
    return found and found[0]


def ambiguous_days(t):
    """«Пять семь дней», «от 5 до 7», «3 или 4 дня», «5-7»: какое из чисел верное, неизвестно."""
    joint = r'(?: | ?- ?| до | или | на )'
    return bool(re.search(rf'\b(?:ожидани\w*(?: по)?(?: молоку)?|курс\w*|молоко не сдавать(?: еще)?) (?:от )?\d+{joint}\d+\b', t)
                or re.search(rf'\b\d{{1,2}}{joint}\d{{1,3}} (?:дн|ден|сут)', t))


# ---------- поля сценариев ----------

def _number(t, pattern):
    found = re.search(pattern, t)
    return float(found[1]) if found else None


def _int(value):
    return int(value) if value is not None and value == int(value) else value


def event_date(t, original, today):
    if 'позавчера' in t:
        return (today - dt.timedelta(days=2)).isoformat()
    if 'вчера' in t:
        return (today - dt.timedelta(days=1)).isoformat()
    if 'сегодня' in t:
        return today.isoformat()
    months = 'январ феврал март апрел ма[йя] июн июл август сентябр октябр ноябр декабр'.split()
    found = re.search(r'\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b', original)
    try:
        if found:
            return dt.date(int(found[3]), int(found[2]), int(found[1])).isoformat()
        for number, month in enumerate(months, 1):
            found = re.search(rf'\b(\d{{1,2}}) {month}\w*', t)
            if found:
                date = dt.date(today.year, number, int(found[1]))
                return (date if date <= today else date.replace(year=today.year - 1)).isoformat()
    except ValueError:
        return None
    return None


def _quarter(t):
    side = re.search(r'\b(лев|прав)\w*', t)
    place = re.search(r'\b(передн|задн)\w*', t)
    if side and place:
        return f"{'п' if place[1] == 'передн' else 'з'}/{'л' if side[1] == 'лев' else 'п'}", False
    return None, bool(place or side) and 'четверт' in t


def _after(original, word, limit=3):
    """Слова после ключевого — в исходном написании."""
    found = re.search(rf'(?i)\b{word}\w*[\s:—-]+(.+)', original)
    if not found:
        return None
    stop = r'(?i)^(ожидани|курс|доз|диагноз|коммент|примечан|сери|молок|результат|четверт|вчера|сегодня|препарат)'
    words = []
    for w in re.split(r'\s+', re.split(r'[,;]|\.(?!\d)', found[1])[0].strip()):
        if not w or re.match(stop, w) or len(words) == limit:
            break
        words.append(w)
    return ' '.join(words) or None


def health_fields(con, t, original, out, warnings):
    norm = lambda s: ' '.join(clean(s).split())
    known = rows(con.execute('SELECT drug FROM treatment GROUP BY drug ORDER BY count(*) DESC LIMIT 60'))
    drug = next((d['drug'] for d in sorted(known, key=lambda d: -len(d['drug'])) if norm(d['drug']) in t), None)
    rest = t.replace(norm(drug), ' ') if drug else t  # «Мастиет форте» не должен читаться как диагноз
    drug = drug or _after(original, 'препарат')
    if drug:
        out['drug'] = drug
    names = [name for name, pattern in DIAGNOSES if re.search(pattern, rest)]
    if 'Кетоз субклинический' in names and 'Кетоз' in names:
        names.remove('Кетоз')
    if names:
        out['diagnosis'] = names[0]
        if len(names) > 1:
            warnings.append(f'Названо несколько диагнозов: подставлен «{names[0]}», остальные внесите отдельно.')
    quarter, unclear = _quarter(rest)
    if quarter:
        out['udder_quarter'] = quarter
    elif unclear:
        warnings.append('Четверть вымени названа не полностью: выберите вручную.')
    if ambiguous_days(rest):
        warnings.append('Названо несколько чисел для срока: курс и ожидание по молоку введите вручную.')
        return
    course = _number(rest, r'\bкурс\w* (\d+)') or _number(rest, r'\b(\d+) (?:дн\w*|ден\w*|сут\w*) курс')
    if course is not None:
        out['course_days'] = _int(course)
    if re.search(r'без (?:ожидани|ограничени)|молоко без ограничени', rest):
        out['milk_hold_days'] = 0
    else:
        hold = (_number(rest, r'\bожидани\w*(?: по)?(?: молоку)? (\d+)')
                or _number(rest, r'молоко (?:не сдавать|выбраковывать)(?: еще)? (\d+)')
                or _number(rest, r'\b(\d+) (?:дн\w*|ден\w*|сут\w*) (?:ожидани|без молока)'))
        if hold is not None:
            out['milk_hold_days'] = _int(hold)


def procedure_fields(con, user, t, original, out, warnings):
    procedures = fast.config(con, user)['procedures']
    kind = True if re.search(r'вакцин|привив|привит', t) else False if re.search(r'исследован|анализ|проб', t) else None
    scored = []
    for p in procedures:
        words = [w for w in clean(p['name']).split() if w not in ('вакцинация', 'против', 'исследование', 'на', 'обработка')]
        score = sum(1 for w in words if len(w) >= 2 and re.search(rf'\b{re.escape(w[:5].rstrip("."))}', t))
        if p['name'] == 'Туберкулинизация' and re.search(r'туберкул', t):
            score += 1
        if score and p['name'].startswith(('Вакцинация', 'Исследование')) and clean(p['name'])[:6] in t:
            score += 0.5  # «исследование на лейкоз» точнее, чем запись «Лейкоз»
        if score and (kind is None or p['vaccination'] == kind):
            scored.append((score, p))
    best = [p for score, p in scored if score == max(s for s, _ in scored)] if scored else []
    if len(best) == 1:
        picked = best[0]
        out['type'] = picked['name']
        if not picked['vaccination']:
            if re.search(r'\bне (?:отрицательн|положительн)', t):
                warnings.append('Результат назван через отрицание: выберите вручную.')
            elif re.search(r'отрицательн', t):
                out['result'] = 'NEG'
            elif re.search(r'положительн', t):
                out['result'] = 'POS'
            elif re.search(r'не известен|неизвестен|ожидаем|еще нет', t):
                out['result'] = 'UNKNOWN'
    elif best:
        warnings.append('Мероприятие названо неоднозначно: выберите вручную.')
    series = re.search(r'(?i)\bсери[яюи]\w*[\s:№]*(?:номер\s*)?([\w\-/]*\d[\w\-/]*)', original)
    if series:
        out['series'] = series[1]
    product = _after(original, 'препарат')
    if product:
        out['product'] = product


def group_name(t, groups):
    """Группа, все слова которой (по началу слова) есть во фразе после глагола перевода."""
    aliases = {'Родильное': r'родильн\w*(?! парез)', 'Госпиталь': r'госпитал', 'Раздой': r'\bраздо',
               'Сухостой': r'сухосто', 'Новотельные': r'новотельн', 'Профилакторий': r'профилактори',
               'Карантин': r'карантин', 'Нетели': r'\bнетел(?:и|ей|ям)\b', 'Дойное 1': r'дойн\w* (?:группу )?1\b|перв\w* дойн',
               'Дойное 2': r'дойн\w* (?:группу )?2\b|втор\w* дойн', 'Телята до 3 мес': r'телят',
               'Телки 3-6 мес': r'телк\w* (?:от )?3(?:-| до | )6', 'Телки 6-12 мес': r'телк\w* (?:от )?6(?:-| до | )12',
               'Телки случного возраста': r'случн'}
    return [g for g in groups if re.search(aliases.get(g, re.escape(clean(g))), t)]


def calving_fields(t, out):
    for value, pattern in (('тяжёлый', r'тяжел'), ('с помощью', r'с помощью|помогали|вспоможени'), ('лёгкий', r'легк')):
        if re.search(pattern, t):
            out['ease'] = value
            break
    if re.search(DIAGNOSES[1][1], t):
        out['retained_placenta'] = True
    marks = list(re.finditer(r'\b(телочк\w*|телк\w*|бычок|бычка|бычк\w*)', t))
    marks = [m for m in marks if not re.search(r'отелил\w*$', t[:m.end()])]
    for i, mark in enumerate(marks[:2], 1):
        end = marks[i].start() if i < len(marks) else len(t)
        part = t[mark.end():end]
        out[f'sex{i}'] = 'M' if mark[1].startswith('быч') else 'F'
        number = re.search(r'\b(?:номер\w*|инв\w*|бирк\w*) (\d+)', part)
        if number:
            out[f'inv{i}'] = number[1]
        weight = _number(part, r'\bвес\w* (\d+(?:\.\d+)?)') or _number(part, r'\b(\d+(?:\.\d+)?) (?:кг|килограм)')
        if weight is not None:
            out[f'weight{i}'] = _int(weight)
        if re.search(r'мертв|не выжил|погиб', part):
            out[f'dead{i}'] = True


def milk_fields(t, out):
    kg = (_number(t, r'(?:удой|удоя|надой|надоил\w*|дойка)(?: за сутки)? (\d+(?:\.\d+)?)')
          or _number(t, r'\b(\d+(?:\.\d+)?) (?:литр|л\b|кг|килограм)'))
    if kg is not None:
        out['milk_kg'] = _int(kg)
    for name, pattern in (('fat_pct', r'жир\w*'), ('protein_pct', r'бел[ок]\w*')):
        found = re.search(rf'\b{pattern} (\d+(?:\.\d+)?)(?: и (\d)\b)?', t)
        if found:
            out[name] = float(f'{found[1]}.{found[2]}') if found[2] else _int(float(found[1]))
    scc = _number(t, r'(?:соматик\w*|соматическ\w*(?: клетк\w*)?|\bск\b) (\d+)')
    if scc is not None:
        out['scc'] = _int(scc)


def fields_for(con, user, kind, t, original, animal, today):
    out, warnings = {}, []
    date = event_date(t, original, today)
    if date and date > today.isoformat():
        warnings.append('Названная дата в будущем: оставлена сегодняшняя.')
    elif date:
        out['date'] = date
    cfg = fast.config(con, user)
    if kind == 'health':
        health_fields(con, t, original, out, warnings)
    elif kind == 'recovery' and animal:
        cases = fast.active_cases(con, animal['animal_id'])
        named = [name.lower() for name, pattern in DIAGNOSES if re.search(pattern, t)]
        matching = [c for c in cases if any(x in c['raw_text'].lower() for x in named)] if named else cases
        if len(matching) == 1:
            out['case_id'] = matching[0]['case_id']
        elif len(cases) > 1:
            warnings.append('Незакрытых лечений несколько: выберите, какое закрыть.')
    elif kind == 'vet_procedure':
        procedure_fields(con, user, t, original, out, warnings)
    elif kind == 'insemination':
        for bull in cfg['bulls']:
            if re.search(rf"\b{re.escape(clean(bull['name'])[:5])}", t) or bull['code'].lower() in original.lower():
                out['bull_id'] = bull['id']
                break
        if re.search(r'наблюдени', t):
            out['heat_method'] = 'наблюдение'
        elif 'синхрониз' in t:
            out['heat_method'] = 'синхронизация'
        if re.search(r'сексирован|заданн\w* пол', t):
            out['sexed'] = True
        technician = _after(original, 'техник', 2)
        if technician:
            out['technician'] = technician
    elif kind == 'pregnancy_check':
        if re.search(r'не ?стельн|ялов|не подтвердил', t):
            out['result'] = 'OPEN'
        elif 'стельн' in t:
            out['result'] = 'PREGNANT'
    elif kind == 'movement':
        found = group_name(t, cfg['groups'])
        if len(found) == 1:
            if animal and found[0] == animal['current_group']:
                warnings.append(f'Животное уже в группе «{found[0]}».')
            else:
                out['to_group'] = found[0]
        elif found:
            warnings.append('Названо несколько групп: выберите вручную.')
        reason = _after(original, '(?:основание|причина)', 8)
        if reason:
            out['reason'] = reason
    elif kind == 'calving':
        calving_fields(t, out)
    elif kind == 'milk_test':
        milk_fields(t, out)
    return out, warnings


REQUIRED = {'health': ('diagnosis', 'drug', 'milk_hold_days'), 'recovery': (), 'vet_procedure': ('type',),
            'insemination': ('bull_id',), 'pregnancy_check': ('result',), 'movement': ('to_group',),
            'calving': ('ease', 'sex1', 'inv1'), 'milk_test': ('milk_kg',)}


def parse(con, user, data):
    """data: text и, если на экране уже открыта карточка, animal_id."""
    allowed = [key for key, _ in fast.SCENARIOS.get(user.role, [])]
    if not allowed:
        raise Forbidden('Ваша роль не вносит события')
    original = data.get('text')
    if not isinstance(original, str) or not original.strip():
        raise Invalid('Произнесите или введите фразу')
    if len(original) > MAX_TEXT:
        raise Invalid(f'Слишком длинная фраза: не больше {MAX_TEXT} знаков')
    original = ' '.join(original.split())
    note = None
    comment = re.search(r'(?i)\b(?:комментари[йи]|примечани[ея]|заметка)\b[\s:,—-]*(.*)$', original)
    if comment:  # всё после слова «комментарий» — только текст комментария
        note, original = comment[1].strip() or None, original[:comment.start()].strip(' ,.;—-')
    t = clean(original)
    warnings = []

    kind, values = animal_reference(t)
    matches = find_animals(con, user, kind, values)
    from_context = False
    if not matches and kind in ('INV', 'INJ'):
        where = ' на вашем участке' if user.role == 'operator' else ''
        warnings.append(f'{"Инв. № " if kind == "INV" else "ИНЖ "}{values[0]} не найден среди животных в стаде{where}.')
    elif not matches and data.get('animal_id') not in (None, ''):
        animal_id = as_id(data['animal_id'], 'животное')
        access.require_animal(con, user, animal_id)
        matches = rows(con.execute(f"""SELECT p.animal_id, p.inv, p.inj, p.name, p.sex, p.current_group FROM v_passport p
            WHERE {HERD} AND p.animal_id = ?""", (animal_id,)))
        if matches:
            from_context = True
            warnings.append(f'Животное во фразе не названо: взята открытая карточка № {matches[0]["inv"]}.')
    if not matches and kind not in ('INV', 'INJ'):
        warnings.append('Не понял, о каком животном речь: назовите «корова» и инв. №, ИНЖ или кличку.')
    if len(matches) > 1:
        warnings.append('Подходит несколько животных: выберите нужное.')
    animal = matches[0] if len(matches) == 1 else None

    # «причина по удою» и «после отела» — пояснения, а не ещё одно действие
    acting = re.sub(r'\b(?:причина|основание)\b.*$|после отела', ' ', t)
    denied = negation(acting)
    found = [] if denied else intents(acting)
    if denied:  # не угадываем, что именно отрицается и что из остального относится к делу
        warnings.append(f'Во фразе есть отрицание («{denied}»): форма не заполнена. Выберите действие кнопкой '
                        'или скажите, что нужно записать, без «не» и «нет».')
    usable = [k for k in found if k in allowed]
    scenario = usable[0] if usable else None
    for other in found:
        if other == scenario:
            continue
        if other in allowed:
            warnings.append(f'Во фразе есть ещё действие «{NAMES[other]}»: внесите его отдельно.')
        else:
            warnings.append(f'«{NAMES[other]}» недоступно вашей роли (вносит {ROLE_OF[other]}): не подставлено.')
    if not found and not denied:
        warnings.append('Не понял, какое событие: назовите действие или выберите кнопку.')

    fields = {}
    if scenario:
        fields, extra = fields_for(con, user, scenario, t, original, animal, dt.date.today())
        warnings += extra
        if note:
            fields['reason' if scenario == 'movement' else 'note'] = note
            if scenario not in ('health', 'recovery', 'calving', 'movement'):
                del fields['note']
                warnings.append('У этого события нет поля комментария: он не перенесён.')
    missing = [name for name in REQUIRED.get(scenario, ()) if name not in fields]
    if scenario == 'calving' and fields.get('dead1') and 'inv1' in missing:
        missing.remove('inv1')
    return {'text': original, 'animal': animal, 'matches': matches, 'from_context': from_context,
            'scenario': scenario, 'scenario_title': scenario and NAMES[scenario], 'fields': fields,
            'missing': missing, 'warnings': warnings}
