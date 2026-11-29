"""Нормализация значений и словари алиасов (раздел 1 ARCHITECTURE.md)."""
import datetime as dt
import re


class Bad(ValueError):
    """Значение не распознано: строка уходит в карантин."""


def date(v, required=True):
    if v is None:
        if required:
            raise Bad('нет даты')
        return None
    if isinstance(v, dt.date):
        return v.isoformat()
    s = str(v).strip()
    for fmt in ('%Y-%m-%d', '%d.%m.%Y', '%d.%m.%y', '%d/%m/%Y'):  # всегда день-месяц-год
        try:
            return dt.datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    raise Bad(f'не разобрана дата: {s!r}')


def inj(v):
    if v is None:
        return None
    s = re.sub(r'\s', '', str(v)).upper().translate(str.maketrans('КТ', 'KT'))
    if re.fullmatch(r'T\d{9}', s):
        s = 'KZ' + s
    if not re.fullmatch(r'KZT\d{9}', s):
        raise Bad(f'ИНЖ неверного формата: {v!r}')
    return s


def inv(v):
    if v is None:
        return None
    s = str(v).strip()
    if not re.fullmatch(r'\d+', s):
        raise Bad(f'инв. № не число: {v!r}')
    return s


def number(v):
    if v is None:
        return None
    try:
        return float(str(v).replace(',', '.').strip())
    except ValueError:
        raise Bad(f'не число: {v!r}')


def integer(v):
    n = number(v)
    if n is None:
        return None
    if not n.is_integer():
        raise Bad(f'не целое число: {v!r}')
    return int(n)


def key(v):
    return re.sub(r'\s+', ' ', str(v).strip().lower().replace('ё', 'е'))


def choose(v, table, what):
    if v is None:
        raise Bad(f'пусто: {what}')
    try:
        return table[key(v)]
    except KeyError:
        raise Bad(f'неизвестное значение ({what}): {v!r}')


def _aliases(groups):
    return {key(a): name for name, extra in groups.items() for a in [name, *extra]}


GROUPS = _aliases({
    'Карантин': [], 'Профилакторий': [], 'Телята до 3 мес': [], 'Телки 3-6 мес': [],
    'Телки 6-12 мес': ['Тёлки 6-12 мес.'], 'Телки случного возраста': [], 'Нетели': [],
    'Сухостой': ['Сухостойные'], 'Родильное': [], 'Новотельные': [], 'Раздой': [],
    'Дойное 1': ['Дойная гр. 1', 'дойн.1'], 'Дойное 2': ['Дойная гр. 2'], 'Госпиталь': [],
})
# Голштино-фризскую и виды помесей не объединяем до подтверждения зоотехником.
BREEDS = _aliases({
    'Голштинская': ['голшт.'], 'Голштино-фризская': [], 'Чёрно-пёстрая': ['ч/п', 'черно-пестр.'],
    'Помесь с ангусом': ['Ангус x голшт.', 'помесь (ангус)'], 'Помесь': [], 'Абердин-ангусская': [],
})
DIAGNOSES = _aliases({
    'Мастит': ['Мастит клинический', 'мастит кл.', 'Мастит (з/л четв.)', 'Мастит (п/п четв.)'],
    'Эндометрит': ['Послеродовой эндометрит', 'эндометрит острый'],
    'Кетоз': [], 'Кетоз субклинический': ['кетоз субклин.'], 'Задержание последа': [], 'Пододерматит': [],
    'Ламинит': [], 'Болезнь Мортелларо': [], 'Язва подошвы': [], 'Хромота': [], 'Прерывание стельности': [],
    'Гипокальциемия': [], 'Родильный парез': [],
})
SEX = {key(k): v for k, v in {'тёлка': 'F', 'бычок': 'M'}.items()}
CALF_SEX = {key(k): v for k, v in {'т': 'F', 'тёлочка': 'F', 'б': 'M', 'бычок': 'M'}.items()}
PREG = {key('стельная'): 'PREGNANT', key('яловая'): 'OPEN'}
VET_RESULT = {'отр.': 'NEG', 'отр': 'NEG', 'отрицательно': 'NEG', 'пол.': 'POS', '-': 'UNKNOWN'}
