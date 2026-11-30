"""Изменение настроек специалистом и пересчёт зависящих от них значений."""
import json

from .. import db, flags, normalize as n, settings
from .core import Invalid, require_text, transaction


def listing(con, user):
    user.require('settings.view')
    return {'items': [{**s, 'editable': user.can(f"settings.{s['owner']}")} for s in settings.describe(con)
                      if not s.get('private') or user.can(f"settings.{s['owner']}")]}


def _recalculate(con, key):
    """Производные значения следуют правилам; исходные данные не меняются."""
    cfg = settings.load(con)
    changed = 0
    if key in ('milk_min_kg', 'milk_max_kg'):
        for r in con.execute('SELECT id, milk_kg, milk_raw FROM milk_test WHERE milk_raw IS NOT NULL').fetchall():
            value = settings.milk_value(n.number(r['milk_raw']), cfg)
            if value != r['milk_kg']:
                db.update(con, 'milk_test', r['id'], {'milk_kg': value})
                changed += 1
    if key.startswith('milk_hold_'):
        for r in con.execute("""SELECT t.id, t.milk_hold_until, t.course_days, t.milk_hold_days, h.date
                FROM treatment t JOIN health_case h ON h.id = t.case_id
                WHERE t.hold_override IS NULL""").fetchall():  # назначенное ветврачом не пересчитывается
            value = settings.milk_hold_until(r['date'], r['course_days'], r['milk_hold_days'], cfg)
            if value != r['milk_hold_until']:
                db.update(con, 'treatment', r['id'], {'milk_hold_until': value})
                changed += 1
    return changed


def change(con, user, key, data):
    """data: value, confirmed, reason."""
    if key not in settings.DEFAULTS:
        raise Invalid('Неизвестная настройка')
    user.require(f"settings.{settings.DEFAULTS[key]['owner']}")
    reason = require_text(data.get('reason'), 'основание изменения')
    try:
        value = settings.parse(key, data.get('value'))
    except (ValueError, TypeError) as e:
        raise Invalid(str(e))
    confirmed = int(bool(data.get('confirmed')))
    with transaction(con):
        future = {**settings.load(con), key: value}
        if future['milk_min_kg'] >= future['milk_max_kg']:
            raise Invalid('Нижняя граница удоя должна быть меньше верхней')
        stored = json.dumps(value)
        old = con.execute('SELECT * FROM setting WHERE key = ?', (key,)).fetchone()
        with db.acting(con, user.id, 'ui', reason=reason):
            if old is None:
                db.insert(con, 'setting', {'key': key, 'value': stored, 'confirmed': confirmed})
            else:
                db.update(con, 'setting', old['id'], {'value': stored, 'confirmed': confirmed})
        with db.acting(con, user.id, 'recalc', reason=f'пересчёт после изменения настройки: {reason}'):
            changed = _recalculate(con, key)
        flags.refresh(con)
    return {'ok': True, 'recalculated': changed}
