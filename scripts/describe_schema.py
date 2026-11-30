"""Собирает docs/DATABASE.md из настоящей схемы базы.

    python scripts/describe_schema.py

Скрипт создаёт пустую базу в памяти (schema.sql + миграции) и читает из неё таблицы, колонки, связи
и ограничения. Смысл таблиц и полей задан словарями ниже. Тест tests/test_docs.py падает, если схема
изменилась, а документ не пересобран или у новой колонки нет описания.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from passport import db  # noqa: E402

OUTPUT = ROOT / 'docs' / 'DATABASE.md'

# Разделы документа и назначение таблиц
SECTIONS = {
    'Животные и справочники': {
        'animal': 'Карточка животного. Статус и текущая группа здесь не хранятся: они вычисляются по выбытию и перемещениям.',
        'animal_identifier': 'История номеров животного: инвентарный, ИНЖ, номер страны происхождения.',
        'bull': 'Быки-производители.',
        'bull_alias': 'Варианты написания быка в файле → бык.',
        'ref_item': 'Общий справочник: породы, группы, диагнозы и т. п. (различаются полем kind).',
        'ref_alias': 'Варианты написания значения справочника в файле.',
    },
    'Учёт событий': {
        'insemination': 'Осеменения.',
        'pregnancy_check': 'Результаты УЗИ по конкретному осеменению.',
        'calving': 'Отёлы (двойня — один отёл).',
        'calving_calf': 'Телята отёла.',
        'milk_test': 'Контрольные дойки: удой и качество молока.',
        'health_case': 'Случаи заболеваний.',
        'treatment': 'Назначения по случаю заболевания и ожидание по молоку.',
        'vet_procedure': 'Вакцинации и исследования.',
        'movement': 'Перемещения между группами.',
        'disposal': 'Выбытие: продажа, выбраковка, гибель.',
    },
    'Импорт и качество данных': {
        'import_batch': 'Одна загрузка файла Excel.',
        'import_row': 'Каждая строка загруженного файла с исходными значениями и итогом разбора.',
        'blocked_key': 'Записи, отменённые или исправленные вручную: импорт не создаёт их заново.',
        'dq_issue': 'Флаги неполной истории и противоречий (правила в passport/flags.py).',
        'decision': 'Решения специалистов по карантину, флагам и спорным карточкам.',
        'setting': 'Изменённые пороги и правила (значения по умолчанию — settings_defaults.json).',
    },
    'Пользователи, журнал и операции': {
        'app_user': 'Учётные записи.',
        'user_group': 'Участки (группы), назначенные оператору.',
        'session': 'Сессии входа.',
        'auth_event': 'Входы, выходы и изменения учётных записей. Неизменяема.',
        'session_ctx': 'Кто и по какому каналу пишет прямо сейчас; читается триггерами журнала.',
        'audit_log': 'Журнал изменений: заполняется триггерами базы, изменить или удалить запись нельзя.',
        'reversal': 'Снимки отменённых записей. Неизменяема.',
        'fast_entry': 'Записи, сделанные через «Быстрое внесение» (защита от повторной отправки).',
        'group_entry': 'Групповые операции: вакцинация или исследование группы.',
        'group_entry_item': 'Записи, созданные групповой операцией.',
        'passport_issue': 'Выданные выписки из паспорта со снимком содержимого. Неизменяема.',
    },
}

VIEWS = {
    'v_current_group': 'Текущая группа: последнее перемещение; незакрытый госпиталь перекрывает его.',
    'v_passport': 'Паспорт в одну строку: номера, группа, статус, лактация, полнота, критичные флаги.',
    'v_lactation': 'Лактации: отёл, запуск, число замеров и средний удой.',
    'v_quarantine': 'Строки файла, не загруженные в учёт и ещё не разобранные.',
    'v_timeline': 'Все события животного одной лентой.',
}

# Колонки, которые означают одно и то же во всех таблицах
COMMON = {
    'id': 'первичный ключ',
    'animal_id': 'животное',
    'date': 'дата события (ГГГГ-ММ-ДД)',
    'source': 'откуда запись: import, manual или derived (восстановлена)',
    'import_row_id': 'строка файла, из которой создана запись',
    'version': 'номер версии: защита от одновременной правки',
    'voided_at': 'когда запись аннулирована (физически не удаляется)',
    'user_id': 'пользователь',
    'created_at': 'когда создано (UTC)',
    'reason': 'причина или основание',
    'comment': 'комментарий',
    'name': 'название или кличка',
    'kind': 'вид',
    'status': 'состояние',
    'type': 'вид мероприятия',
    'sex': 'пол: F — самка, M — самец',
    'result': 'результат',
    'request_id': 'идентификатор отправки формы: повтор не создаёт дубль',
    'record_id': 'id созданной записи',
    'audit_id': 'строка журнала об этой записи',
    'product': 'препарат или метод',
    'series': 'серия препарата',
    'message': 'пояснение',
}

COLUMNS = {
    'animal': {
        'inj': 'ИНЖ: KZT и 9 цифр; уникален среди действующих карточек', 'birth_date': 'дата рождения',
        'breed_id': 'порода', 'origin': 'происхождение', 'foreign_no': 'номер страны происхождения',
        'arrival_date': 'дата поступления', 'dam_id': 'мать', 'sire_bull_id': 'отец (бык)',
        'record_state': 'active, stub (восстановлена), suspect_duplicate, merged',
        'merged_into_id': 'карточка, с которой объединена', 'src_status': 'статус, как в файле',
        'src_group_id': 'группа, как в файле', 'note': 'примечание',
    },
    'animal_identifier': {
        'kind': 'INV, INJ или FOREIGN', 'value': 'номер после нормализации', 'raw_value': 'номер, как в файле',
        'valid_from': 'номер действует с', 'valid_to': 'номер действует по',
    },
    'bull': {'code': 'код быка', 'breed_id': 'порода', 'supplier': 'поставщик', 'country': 'страна'},
    'bull_alias': {'alias': 'написание в файле', 'bull_id': 'бык'},
    'ref_item': {'kind': 'вид справочника'},
    'ref_alias': {'kind': 'вид справочника', 'alias': 'написание в файле', 'ref_id': 'значение справочника'},
    'insemination': {
        'bull_id': 'бык', 'sexed': 'семя с заданным полом', 'technician': 'техник-осеменатор',
        'heat_method': 'как выявили готовность',
    },
    'pregnancy_check': {'insemination_id': 'осеменение', 'result': 'PREGNANT — стельная, OPEN — яловая'},
    'calving': {
        'dam_id': 'корова', 'lactation_no': 'номер лактации', 'ease': 'ход отёла',
        'retained_placenta': 'задержание последа', 'note': 'примечание',
    },
    'calving_calf': {
        'calving_id': 'отёл', 'seq': 'порядковый номер телёнка', 'calf_animal_id': 'карточка телёнка',
        'inv_raw': 'инв. № телёнка', 'weight_kg': 'вес, кг', 'alive': 'родился живым',
        'lactation_no_src': 'номер лактации, как в файле',
    },
    'milk_test': {
        'test_date': 'дата контрольной дойки', 'calving_id': 'отёл, начавший лактацию', 'milk_kg': 'удой за сутки, кг',
        'milk_raw': 'удой, как в файле', 'fat_pct': 'жир, %', 'protein_pct': 'белок, %',
        'scc': 'соматические клетки, тыс./мл', 'dim_src': 'дни доения, как в файле',
    },
    'health_case': {
        'diagnosis_id': 'диагноз', 'udder_quarter': 'четверть вымени', 'raw_text': 'диагноз, как записан',
        'recovered_on': 'дата выздоровления', 'recovery_note': 'комментарий о выздоровлении',
    },
    'treatment': {
        'case_id': 'случай заболевания', 'drug': 'препарат', 'dose_text': 'доза текстом', 'route': 'способ введения',
        'course_days': 'курс, дней', 'milk_hold_days': 'ожидание по молоку, дней',
        'milk_hold_until': 'молоко не сдавать по эту дату', 'vet': 'ветврач',
        'hold_override': 'конец ожидания, назначенный ветврачом вместо расчётного',
    },
    'vet_procedure': {'result': 'NEG, POS, UNKNOWN или NA (вакцинация)', 'result_raw': 'результат, как в файле'},
    'movement': {
        'from_group_id': 'откуда', 'to_group_id': 'куда',
        'kind': 'entry (вход), transfer, hospital_in, hospital_out',
    },
    'disposal': {'type': 'вид выбытия', 'live_weight_kg': 'живой вес, кг', 'act_no': 'номер акта (уникален)'},
    'import_batch': {
        'file_name': 'имя файла', 'sha256': 'контрольная сумма файла', 'status': 'committed или rolled_back',
        'rolled_back_at': 'когда откатана', 'rolled_back_by': 'кто откатил', 'rollback_reason': 'причина отката',
    },
    'import_row': {
        'batch_id': 'загрузка', 'sheet': 'лист Excel', 'row_no': 'номер строки', 'raw': 'исходные значения (JSON)',
        'row_hash': 'хэш содержимого: узнаёт ту же строку в другой загрузке',
        'status': 'inserted, updated, unchanged, merged, conflict, quarantine, pending', 'warnings': 'замечания',
    },
    'blocked_key': {'table_name': 'таблица', 'key': 'натуральный ключ записи (JSON)'},
    'dq_issue': {
        'rule': 'код правила', 'severity': 'critical, conflict, gap или info', 'ref': 'к чему относится флаг',
        'status': 'open, resolved или waived', 'resolution': 'почему снят', 'resolved_by': 'кто снял',
        'first_seen': 'когда обнаружен',
    },
    'decision': {
        'target_type': 'quarantine, issue или card', 'target_key': 'ключ объекта', 'action': 'принятое решение',
        'animal_ref': 'номер животного на момент решения',
    },
    'setting': {'key': 'имя настройки', 'value': 'значение (JSON)', 'confirmed': 'подтверждено специалистом'},
    'app_user': {
        'login': 'логин', 'role': 'zootech, vet, operator, manager (admin — консоль)', 'full_name': 'ФИО',
        'password_hash': 'хэш пароля (scrypt)', 'is_active': 'учётная запись действует', 'is_demo': 'демо-аккаунт',
    },
    'user_group': {'group_name': 'название участка'},
    'session': {
        'token_hash': 'SHA-256 токена из cookie', 'expires_at': 'действует до', 'last_seen': 'последнее обращение',
        'revoked_at': 'когда отозвана',
    },
    'auth_event': {
        'occurred_at': 'когда', 'login': 'логин', 'event': 'вход, выход, изменение учётной записи',
        'by_user_id': 'кто изменил', 'details': 'подробности (JSON)',
    },
    'session_ctx': {'channel': 'ui, import, api, recalc, rollback, reversal', 'batch_id': 'загрузка'},
    'audit_log': {
        'occurred_at': 'когда (UTC)', 'role': 'роль автора', 'entity': 'таблица', 'entity_id': 'id записи',
        'action': 'insert, update, void, cancel, rollback_delete', 'old_values': 'прежние значения (JSON)',
        'new_values': 'новые значения (JSON)', 'channel': 'канал изменения', 'import_batch_id': 'загрузка',
        'user_name': 'ФИО автора на момент изменения',
    },
    'reversal': {'record_type': 'вид записи', 'snapshot': 'полный снимок отменённых строк (JSON)'},
    'fast_entry': {'scenario': 'сценарий быстрого внесения', 'record_type': 'вид записи', 'summary': 'краткое описание'},
    'group_entry': {'group_name': 'группа'},
    'group_entry_item': {'entry_id': 'групповая операция'},
    'passport_issue': {
        'number': 'номер выписки', 'purpose': 'назначение', 'recipient': 'кому выдана',
        'issued_by_name': 'кто выдал', 'issued_role': 'его роль', 'issued_at': 'когда выдана',
        'snapshot': 'содержимое на момент выдачи (JSON)', 'checksum': 'SHA-256 содержимого',
    },
}

# Связи, которые есть по смыслу, но не объявлены внешними ключами
LOGICAL = [
    ('audit_log.user_id → app_user.id', 'журнал переживает любые изменения учётных записей'),
    ('audit_log.entity + entity_id → любая таблица учёта', 'ссылка на запись, которой может уже не быть'),
    ('dq_issue.ref → запись, к которой относится флаг', 'тип записи зависит от правила'),
    ('fast_entry.record_id, group_entry_item.record_id → таблицы учёта', 'тип записи — record_type или вид мероприятия'),
    ('setting.key → settings_defaults.json', 'список настроек задан в коде'),
    ('user_group.group_name → ref_item (kind = group)', 'участок задаётся названием'),
]


def description(table, column):
    return COLUMNS.get(table, {}).get(column) or COMMON.get(column)


def structure(con):
    """{таблица: (колонки, внешние ключи, уникальные наборы колонок)} из настоящей базы."""
    out = {}
    for (table,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite%'"):
        columns = con.execute(f'PRAGMA table_info({table})').fetchall()
        keys = {r['from']: f"{r['table']}.{r['to']}" for r in con.execute(f'PRAGMA foreign_key_list({table})')}
        unique = []
        for index in con.execute(f'PRAGMA index_list({table})').fetchall():
            if index['unique'] and index['origin'] != 'pk':
                names = [r['name'] or 'выражение' for r in con.execute(f"PRAGMA index_info({index['name']})")]
                unique.append(', '.join(names) + (' (с условием)' if index['partial'] else ''))
        out[table] = (columns, keys, sorted(unique))
    return out


def render():
    con = db.connect(':memory:')
    tables = structure(con)
    version = con.execute('PRAGMA user_version').fetchone()[0]
    con.close()
    lines = [
        '# Схема базы данных', '',
        '> Файл собран автоматически: `python scripts/describe_schema.py`. Правки вносите в этот скрипт.', '',
        f'SQLite, версия схемы {version} (`PRAGMA user_version`). Базовая схема — '
        '[passport/schema.sql](../passport/schema.sql), изменения — '
        '[passport/migrations.py](../passport/migrations.py), триггеры журнала — '
        '[passport/db.py](../passport/db.py). Даты хранятся текстом `ГГГГ-ММ-ДД`.', '',
        '## Связи', '', 'Служебные ссылки на строку файла (`import_row_id`) и на пользователя на схеме не показаны.', '',
        '```mermaid', 'erDiagram',
    ]
    for table in sorted(tables):
        for column, target in sorted(tables[table][1].items()):
            parent = target.split('.')[0]
            if column != 'import_row_id' and parent != 'app_user':
                lines.append(f'    {parent} ||--o{{ {table} : "{column}"')
    lines += ['```', '', 'Связи по смыслу, не объявленные внешними ключами:', '']
    lines += [f'- `{link}` — {why}.' for link, why in LOGICAL]
    for section, items in SECTIONS.items():
        lines += ['', f'## {section}']
        for table, purpose in items.items():
            columns, keys, unique = tables[table]
            lines += ['', f'### `{table}`', '', purpose, '', '| Поле | Тип | Обязательно | Связь | Смысл |', '|---|---|---|---|---|']
            for c in columns:
                required = 'да' if c['notnull'] or c['pk'] else ''
                link = f'→ `{keys[c["name"]]}`' if c['name'] in keys else ''
                lines.append(f"| `{c['name']}` | {c['type']} | {required} | {link} | {description(table, c['name']) or ''} |")
            if unique:
                lines += ['', 'Уникально: ' + '; '.join(f'({u})' for u in unique) + '.']
    lines += ['', '## Представления', '', '| Представление | Назначение |', '|---|---|']
    lines += [f'| `{name}` | {text} |' for name, text in VIEWS.items()]
    return '\n'.join(lines) + '\n'


if __name__ == '__main__':
    OUTPUT.parent.mkdir(exist_ok=True)
    OUTPUT.write_text(render(), encoding='utf-8', newline='\n')
    print(f'Записано: {OUTPUT}')
