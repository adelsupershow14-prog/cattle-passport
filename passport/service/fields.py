"""Проверка значений из запросов: общая для добавления и исправления."""
import datetime as dt

from .. import normalize as n
from .core import Invalid

HOSPITAL = 'Госпиталь'
EASE = ('лёгкий', 'с помощью', 'тяжёлый')
DISPOSAL_TYPES = ('продажа', 'выбраковка (продажа)', 'вынужденная выбраковка', 'продажа на племя', 'гибель')


def days(a, b):
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def text(data, key, limit=500):
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, (str, int, float)):
        raise Invalid(f'Неверный тип поля: {key}')
    value = str(value).strip()
    if len(value) > limit:
        raise Invalid(f'Слишком длинное значение: {key}')
    return value or None


def required(data, key, what):
    value = text(data, key)
    if value is None:
        raise Invalid(f'Укажите {what}')
    return value


def option(data, key, allowed, what):
    value = data.get(key)
    if not isinstance(value, str) or value not in allowed:
        raise Invalid(f'Выберите значение: {what}')
    return value


def flag(data, key, default=False):
    value = data.get(key, default)
    if value not in (True, False, 0, 1, None):
        raise Invalid(f'Неверный тип поля: {key}')
    return int(bool(value))


def ranged(data, key, low, high, what, cast=n.number, need=False):
    value = data.get(key)
    if value in (None, ''):
        if need:
            raise Invalid(f'Укажите: {what}')
        return None
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise Invalid(f'Неверный тип поля: {key}')
    value = cast(value)
    if not low <= value <= high:
        raise Invalid(f'{what}: допустимо от {low} до {high}')
    return value


def event_date(data, birth, gone=None):
    date = n.date(data.get('date'))
    if date < birth:
        raise Invalid('Дата раньше рождения животного')
    if date > dt.date.today().isoformat():
        raise Invalid('Дата в будущем')
    if gone and date > gone:
        raise Invalid(f'Животное выбыло {gone}: событие позже выбытия невозможно')
    return date


def ref_id(con, kind, name):
    con.execute('INSERT OR IGNORE INTO ref_item (kind, name) VALUES (?, ?)', (kind, name))
    return con.execute('SELECT id FROM ref_item WHERE kind = ? AND name = ?', (kind, name)).fetchone()[0]


def movement_kind(source, target):
    return ('hospital_in' if target == HOSPITAL else 'hospital_out' if source == HOSPITAL
            else 'entry' if source is None else 'transfer')
