# Схема базы данных

> Файл собран автоматически: `python scripts/describe_schema.py`. Правки вносите в этот скрипт.

SQLite, версия схемы 5 (`PRAGMA user_version`). Базовая схема — [passport/schema.sql](../passport/schema.sql), изменения — [passport/migrations.py](../passport/migrations.py), триггеры журнала — [passport/db.py](../passport/db.py). Даты хранятся текстом `ГГГГ-ММ-ДД`.

## Связи

Служебные ссылки на строку файла (`import_row_id`) и на пользователя на схеме не показаны.

```mermaid
erDiagram
    ref_item ||--o{ animal : "breed_id"
    animal ||--o{ animal : "dam_id"
    animal ||--o{ animal : "merged_into_id"
    bull ||--o{ animal : "sire_bull_id"
    ref_item ||--o{ animal : "src_group_id"
    animal ||--o{ animal_identifier : "animal_id"
    ref_item ||--o{ bull : "breed_id"
    bull ||--o{ bull_alias : "bull_id"
    animal ||--o{ calving : "dam_id"
    animal ||--o{ calving_calf : "calf_animal_id"
    calving ||--o{ calving_calf : "calving_id"
    animal ||--o{ disposal : "animal_id"
    animal ||--o{ dq_issue : "animal_id"
    group_entry ||--o{ group_entry_item : "entry_id"
    animal ||--o{ health_case : "animal_id"
    ref_item ||--o{ health_case : "diagnosis_id"
    import_batch ||--o{ import_row : "batch_id"
    animal ||--o{ insemination : "animal_id"
    bull ||--o{ insemination : "bull_id"
    animal ||--o{ milk_test : "animal_id"
    calving ||--o{ milk_test : "calving_id"
    animal ||--o{ movement : "animal_id"
    ref_item ||--o{ movement : "from_group_id"
    ref_item ||--o{ movement : "to_group_id"
    insemination ||--o{ pregnancy_check : "insemination_id"
    ref_item ||--o{ ref_alias : "ref_id"
    health_case ||--o{ treatment : "case_id"
    animal ||--o{ vet_procedure : "animal_id"
```

Связи по смыслу, не объявленные внешними ключами:

- `audit_log.user_id → app_user.id` — журнал переживает любые изменения учётных записей.
- `audit_log.entity + entity_id → любая таблица учёта` — ссылка на запись, которой может уже не быть.
- `dq_issue.ref → запись, к которой относится флаг` — тип записи зависит от правила.
- `fast_entry.record_id, group_entry_item.record_id → таблицы учёта` — тип записи — record_type или вид мероприятия.
- `setting.key → settings_defaults.json` — список настроек задан в коде.
- `user_group.group_name → ref_item (kind = group)` — участок задаётся названием.

## Животные и справочники

### `animal`

Карточка животного. Статус и текущая группа здесь не хранятся: они вычисляются по выбытию и перемещениям.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `inj` | TEXT |  |  | ИНЖ: KZT и 9 цифр; уникален среди действующих карточек |
| `sex` | TEXT | да |  | пол: F — самка, M — самец |
| `birth_date` | TEXT | да |  | дата рождения |
| `name` | TEXT |  |  | название или кличка |
| `breed_id` | INTEGER |  | → `ref_item.id` | порода |
| `origin` | TEXT |  |  | происхождение |
| `foreign_no` | TEXT |  |  | номер страны происхождения |
| `arrival_date` | TEXT |  |  | дата поступления |
| `dam_id` | INTEGER |  | → `animal.id` | мать |
| `sire_bull_id` | INTEGER |  | → `bull.id` | отец (бык) |
| `record_state` | TEXT | да |  | active, stub (восстановлена), suspect_duplicate, merged |
| `merged_into_id` | INTEGER |  | → `animal.id` | карточка, с которой объединена |
| `src_status` | TEXT |  |  | статус, как в файле |
| `src_group_id` | INTEGER |  | → `ref_item.id` | группа, как в файле |
| `note` | TEXT |  |  | примечание |
| `source` | TEXT | да |  | откуда запись: import, manual или derived (восстановлена) |
| `import_row_id` | INTEGER |  | → `import_row.id` | строка файла, из которой создана запись |
| `version` | INTEGER | да |  | номер версии: защита от одновременной правки |
| `voided_at` | TEXT |  |  | когда запись аннулирована (физически не удаляется) |

Уникально: (inj (с условием)).

### `animal_identifier`

История номеров животного: инвентарный, ИНЖ, номер страны происхождения.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `animal_id` | INTEGER | да | → `animal.id` | животное |
| `kind` | TEXT | да |  | INV, INJ или FOREIGN |
| `value` | TEXT | да |  | номер после нормализации |
| `raw_value` | TEXT |  |  | номер, как в файле |
| `valid_from` | TEXT |  |  | номер действует с |
| `valid_to` | TEXT |  |  | номер действует по |
| `source` | TEXT | да |  | откуда запись: import, manual или derived (восстановлена) |
| `import_row_id` | INTEGER |  | → `import_row.id` | строка файла, из которой создана запись |
| `version` | INTEGER | да |  | номер версии: защита от одновременной правки |
| `voided_at` | TEXT |  |  | когда запись аннулирована (физически не удаляется) |

Уникально: (animal_id, kind, value).

### `bull`

Быки-производители.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `code` | TEXT | да |  | код быка |
| `name` | TEXT |  |  | название или кличка |
| `breed_id` | INTEGER |  | → `ref_item.id` | порода |
| `supplier` | TEXT |  |  | поставщик |
| `country` | TEXT |  |  | страна |

Уникально: (code).

### `bull_alias`

Варианты написания быка в файле → бык.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `alias` | TEXT | да |  | написание в файле |
| `bull_id` | INTEGER | да | → `bull.id` | бык |

### `ref_item`

Общий справочник: породы, группы, диагнозы и т. п. (различаются полем kind).

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `kind` | TEXT | да |  | вид справочника |
| `name` | TEXT | да |  | название или кличка |

Уникально: (kind, name).

### `ref_alias`

Варианты написания значения справочника в файле.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `kind` | TEXT | да |  | вид справочника |
| `alias` | TEXT | да |  | написание в файле |
| `ref_id` | INTEGER | да | → `ref_item.id` | значение справочника |

## Учёт событий

### `insemination`

Осеменения.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `animal_id` | INTEGER | да | → `animal.id` | животное |
| `date` | TEXT | да |  | дата события (ГГГГ-ММ-ДД) |
| `bull_id` | INTEGER | да | → `bull.id` | бык |
| `sexed` | INTEGER | да |  | семя с заданным полом |
| `technician` | TEXT |  |  | техник-осеменатор |
| `heat_method` | TEXT |  |  | как выявили готовность |
| `source` | TEXT | да |  | откуда запись: import, manual или derived (восстановлена) |
| `import_row_id` | INTEGER |  | → `import_row.id` | строка файла, из которой создана запись |
| `version` | INTEGER | да |  | номер версии: защита от одновременной правки |
| `voided_at` | TEXT |  |  | когда запись аннулирована (физически не удаляется) |

Уникально: (animal_id, date).

### `pregnancy_check`

Результаты УЗИ по конкретному осеменению.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `insemination_id` | INTEGER | да | → `insemination.id` | осеменение |
| `date` | TEXT | да |  | дата события (ГГГГ-ММ-ДД) |
| `result` | TEXT | да |  | PREGNANT — стельная, OPEN — яловая |
| `source` | TEXT | да |  | откуда запись: import, manual или derived (восстановлена) |
| `import_row_id` | INTEGER |  | → `import_row.id` | строка файла, из которой создана запись |
| `version` | INTEGER | да |  | номер версии: защита от одновременной правки |
| `voided_at` | TEXT |  |  | когда запись аннулирована (физически не удаляется) |

Уникально: (insemination_id, date).

### `calving`

Отёлы (двойня — один отёл).

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `dam_id` | INTEGER | да | → `animal.id` | корова |
| `date` | TEXT | да |  | дата события (ГГГГ-ММ-ДД) |
| `lactation_no` | INTEGER |  |  | номер лактации |
| `ease` | TEXT |  |  | ход отёла |
| `retained_placenta` | INTEGER | да |  | задержание последа |
| `note` | TEXT |  |  | примечание |
| `source` | TEXT | да |  | откуда запись: import, manual или derived (восстановлена) |
| `import_row_id` | INTEGER |  | → `import_row.id` | строка файла, из которой создана запись |
| `version` | INTEGER | да |  | номер версии: защита от одновременной правки |
| `voided_at` | TEXT |  |  | когда запись аннулирована (физически не удаляется) |

Уникально: (dam_id, date).

### `calving_calf`

Телята отёла.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `calving_id` | INTEGER | да | → `calving.id` | отёл |
| `seq` | INTEGER | да |  | порядковый номер телёнка |
| `calf_animal_id` | INTEGER |  | → `animal.id` | карточка телёнка |
| `inv_raw` | TEXT |  |  | инв. № телёнка |
| `sex` | TEXT |  |  | пол: F — самка, M — самец |
| `weight_kg` | REAL |  |  | вес, кг |
| `alive` | INTEGER | да |  | родился живым |
| `lactation_no_src` | INTEGER |  |  | номер лактации, как в файле |
| `source` | TEXT | да |  | откуда запись: import, manual или derived (восстановлена) |
| `import_row_id` | INTEGER |  | → `import_row.id` | строка файла, из которой создана запись |
| `version` | INTEGER | да |  | номер версии: защита от одновременной правки |
| `voided_at` | TEXT |  |  | когда запись аннулирована (физически не удаляется) |

Уникально: (calving_id, seq).

### `milk_test`

Контрольные дойки: удой и качество молока.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `animal_id` | INTEGER | да | → `animal.id` | животное |
| `test_date` | TEXT | да |  | дата контрольной дойки |
| `calving_id` | INTEGER |  | → `calving.id` | отёл, начавший лактацию |
| `milk_kg` | REAL |  |  | удой за сутки, кг |
| `milk_raw` | TEXT |  |  | удой, как в файле |
| `fat_pct` | REAL |  |  | жир, % |
| `protein_pct` | REAL |  |  | белок, % |
| `scc` | INTEGER |  |  | соматические клетки, тыс./мл |
| `dim_src` | INTEGER |  |  | дни доения, как в файле |
| `source` | TEXT | да |  | откуда запись: import, manual или derived (восстановлена) |
| `import_row_id` | INTEGER |  | → `import_row.id` | строка файла, из которой создана запись |
| `version` | INTEGER | да |  | номер версии: защита от одновременной правки |
| `voided_at` | TEXT |  |  | когда запись аннулирована (физически не удаляется) |

Уникально: (animal_id, test_date).

### `health_case`

Случаи заболеваний.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `animal_id` | INTEGER | да | → `animal.id` | животное |
| `date` | TEXT | да |  | дата события (ГГГГ-ММ-ДД) |
| `diagnosis_id` | INTEGER | да | → `ref_item.id` | диагноз |
| `udder_quarter` | TEXT |  |  | четверть вымени |
| `raw_text` | TEXT | да |  | диагноз, как записан |
| `source` | TEXT | да |  | откуда запись: import, manual или derived (восстановлена) |
| `import_row_id` | INTEGER |  | → `import_row.id` | строка файла, из которой создана запись |
| `version` | INTEGER | да |  | номер версии: защита от одновременной правки |
| `voided_at` | TEXT |  |  | когда запись аннулирована (физически не удаляется) |
| `recovered_on` | TEXT |  |  | дата выздоровления |
| `recovery_note` | TEXT |  |  | комментарий о выздоровлении |

Уникально: (animal_id, date, raw_text).

### `treatment`

Назначения по случаю заболевания и ожидание по молоку.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `case_id` | INTEGER | да | → `health_case.id` | случай заболевания |
| `drug` | TEXT | да |  | препарат |
| `dose_text` | TEXT |  |  | доза текстом |
| `route` | TEXT |  |  | способ введения |
| `course_days` | INTEGER |  |  | курс, дней |
| `milk_hold_days` | INTEGER |  |  | ожидание по молоку, дней |
| `milk_hold_until` | TEXT |  |  | молоко не сдавать по эту дату |
| `vet` | TEXT |  |  | ветврач |
| `source` | TEXT | да |  | откуда запись: import, manual или derived (восстановлена) |
| `import_row_id` | INTEGER |  | → `import_row.id` | строка файла, из которой создана запись |
| `version` | INTEGER | да |  | номер версии: защита от одновременной правки |
| `voided_at` | TEXT |  |  | когда запись аннулирована (физически не удаляется) |
| `comment` | TEXT |  |  | комментарий |
| `hold_override` | TEXT |  |  | конец ожидания, назначенный ветврачом вместо расчётного |

Уникально: (case_id, drug).

### `vet_procedure`

Вакцинации и исследования.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `animal_id` | INTEGER | да | → `animal.id` | животное |
| `date` | TEXT | да |  | дата события (ГГГГ-ММ-ДД) |
| `type` | TEXT | да |  | вид мероприятия |
| `product` | TEXT |  |  | препарат или метод |
| `series` | TEXT |  |  | серия препарата |
| `result` | TEXT | да |  | NEG, POS, UNKNOWN или NA (вакцинация) |
| `result_raw` | TEXT |  |  | результат, как в файле |
| `source` | TEXT | да |  | откуда запись: import, manual или derived (восстановлена) |
| `import_row_id` | INTEGER |  | → `import_row.id` | строка файла, из которой создана запись |
| `version` | INTEGER | да |  | номер версии: защита от одновременной правки |
| `voided_at` | TEXT |  |  | когда запись аннулирована (физически не удаляется) |

Уникально: (animal_id, date, type).

### `movement`

Перемещения между группами.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `animal_id` | INTEGER | да | → `animal.id` | животное |
| `date` | TEXT | да |  | дата события (ГГГГ-ММ-ДД) |
| `from_group_id` | INTEGER |  | → `ref_item.id` | откуда |
| `to_group_id` | INTEGER |  | → `ref_item.id` | куда |
| `reason` | TEXT |  |  | причина или основание |
| `kind` | TEXT | да |  | entry (вход), transfer, hospital_in, hospital_out |
| `source` | TEXT | да |  | откуда запись: import, manual или derived (восстановлена) |
| `import_row_id` | INTEGER |  | → `import_row.id` | строка файла, из которой создана запись |
| `version` | INTEGER | да |  | номер версии: защита от одновременной правки |
| `voided_at` | TEXT |  |  | когда запись аннулирована (физически не удаляется) |

Уникально: (animal_id, date, выражение, выражение).

### `disposal`

Выбытие: продажа, выбраковка, гибель.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `animal_id` | INTEGER | да | → `animal.id` | животное |
| `date` | TEXT | да |  | дата события (ГГГГ-ММ-ДД) |
| `type` | TEXT | да |  | вид выбытия |
| `reason` | TEXT |  |  | причина или основание |
| `live_weight_kg` | REAL |  |  | живой вес, кг |
| `act_no` | TEXT | да |  | номер акта (уникален) |
| `source` | TEXT | да |  | откуда запись: import, manual или derived (восстановлена) |
| `import_row_id` | INTEGER |  | → `import_row.id` | строка файла, из которой создана запись |
| `version` | INTEGER | да |  | номер версии: защита от одновременной правки |
| `voided_at` | TEXT |  |  | когда запись аннулирована (физически не удаляется) |

Уникально: (act_no); (animal_id (с условием)).

## Импорт и качество данных

### `import_batch`

Одна загрузка файла Excel.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `file_name` | TEXT | да |  | имя файла |
| `sha256` | TEXT | да |  | контрольная сумма файла |
| `user_id` | INTEGER | да | → `app_user.id` | пользователь |
| `created_at` | TEXT | да |  | когда создано (UTC) |
| `status` | TEXT | да |  | committed или rolled_back |
| `rolled_back_at` | TEXT |  |  | когда откатана |
| `rolled_back_by` | INTEGER |  | → `app_user.id` | кто откатил |
| `rollback_reason` | TEXT |  |  | причина отката |

### `import_row`

Каждая строка загруженного файла с исходными значениями и итогом разбора.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `batch_id` | INTEGER | да | → `import_batch.id` | загрузка |
| `sheet` | TEXT | да |  | лист Excel |
| `row_no` | INTEGER | да |  | номер строки |
| `raw` | TEXT | да |  | исходные значения (JSON) |
| `row_hash` | TEXT | да |  | хэш содержимого: узнаёт ту же строку в другой загрузке |
| `status` | TEXT | да |  | inserted, updated, unchanged, merged, conflict, quarantine, pending |
| `message` | TEXT |  |  | пояснение |
| `warnings` | TEXT |  |  | замечания |
| `animal_id` | INTEGER |  |  | животное |

Уникально: (batch_id, sheet, row_no).

### `blocked_key`

Записи, отменённые или исправленные вручную: импорт не создаёт их заново.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `table_name` | TEXT | да |  | таблица |
| `key` | TEXT | да |  | натуральный ключ записи (JSON) |
| `reason` | TEXT | да |  | причина или основание |
| `user_id` | INTEGER | да | → `app_user.id` | пользователь |
| `created_at` | TEXT | да |  | когда создано (UTC) |

### `dq_issue`

Флаги неполной истории и противоречий (правила в passport/flags.py).

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `rule` | TEXT | да |  | код правила |
| `severity` | TEXT | да |  | critical, conflict, gap или info |
| `animal_id` | INTEGER |  | → `animal.id` | животное |
| `ref` | TEXT | да |  | к чему относится флаг |
| `message` | TEXT | да |  | пояснение |
| `status` | TEXT | да |  | open, resolved или waived |
| `resolution` | TEXT |  |  | почему снят |
| `resolved_by` | INTEGER |  | → `app_user.id` | кто снял |
| `first_seen` | TEXT | да |  | когда обнаружен |

Уникально: (rule, ref).

### `decision`

Решения специалистов по карантину, флагам и спорным карточкам.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `target_type` | TEXT | да |  | quarantine, issue или card |
| `target_key` | TEXT | да |  | ключ объекта |
| `action` | TEXT | да |  | принятое решение |
| `animal_id` | INTEGER |  |  | животное |
| `animal_ref` | TEXT |  |  | номер животного на момент решения |
| `comment` | TEXT | да |  | комментарий |
| `user_id` | INTEGER | да | → `app_user.id` | пользователь |
| `created_at` | TEXT | да |  | когда создано (UTC) |

### `setting`

Изменённые пороги и правила (значения по умолчанию — settings_defaults.json).

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `key` | TEXT | да |  | имя настройки |
| `value` | TEXT | да |  | значение (JSON) |
| `confirmed` | INTEGER | да |  | подтверждено специалистом |
| `version` | INTEGER | да |  | номер версии: защита от одновременной правки |

Уникально: (key).

## Пользователи, журнал и операции

### `app_user`

Учётные записи.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `login` | TEXT | да |  | логин |
| `role` | TEXT | да |  | zootech, vet, operator, manager (admin — консоль) |
| `full_name` | TEXT |  |  | ФИО |
| `password_hash` | TEXT |  |  | хэш пароля (scrypt) |
| `is_active` | INTEGER | да |  | учётная запись действует |
| `is_demo` | INTEGER | да |  | демо-аккаунт |
| `created_at` | TEXT |  |  | когда создано (UTC) |

Уникально: (login).

### `user_group`

Участки (группы), назначенные оператору.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `user_id` | INTEGER | да | → `app_user.id` | пользователь |
| `group_name` | TEXT | да |  | название участка |

### `session`

Сессии входа.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `token_hash` | TEXT | да |  | SHA-256 токена из cookie |
| `user_id` | INTEGER | да | → `app_user.id` | пользователь |
| `created_at` | TEXT | да |  | когда создано (UTC) |
| `expires_at` | TEXT | да |  | действует до |
| `last_seen` | TEXT | да |  | последнее обращение |
| `revoked_at` | TEXT |  |  | когда отозвана |

Уникально: (token_hash).

### `auth_event`

Входы, выходы и изменения учётных записей. Неизменяема.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `occurred_at` | TEXT | да |  | когда |
| `login` | TEXT | да |  | логин |
| `user_id` | INTEGER |  |  | пользователь |
| `event` | TEXT | да |  | вход, выход, изменение учётной записи |
| `by_user_id` | INTEGER |  |  | кто изменил |
| `details` | TEXT |  |  | подробности (JSON) |

### `session_ctx`

Кто и по какому каналу пишет прямо сейчас; читается триггерами журнала.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `user_id` | INTEGER | да | → `app_user.id` | пользователь |
| `channel` | TEXT | да |  | ui, import, api, recalc, rollback, reversal |
| `batch_id` | INTEGER |  |  | загрузка |
| `reason` | TEXT |  |  | причина или основание |

### `audit_log`

Журнал изменений: заполняется триггерами базы, изменить или удалить запись нельзя.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `occurred_at` | TEXT | да |  | когда (UTC) |
| `user_id` | INTEGER | да |  | пользователь |
| `role` | TEXT | да |  | роль автора |
| `entity` | TEXT | да |  | таблица |
| `entity_id` | INTEGER | да |  | id записи |
| `action` | TEXT | да |  | insert, update, void, cancel, rollback_delete |
| `old_values` | TEXT |  |  | прежние значения (JSON) |
| `new_values` | TEXT |  |  | новые значения (JSON) |
| `reason` | TEXT |  |  | причина или основание |
| `channel` | TEXT | да |  | канал изменения |
| `import_batch_id` | INTEGER |  |  | загрузка |
| `animal_id` | INTEGER |  |  | животное |
| `user_name` | TEXT |  |  | ФИО автора на момент изменения |

### `reversal`

Снимки отменённых записей. Неизменяема.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `record_type` | TEXT | да |  | вид записи |
| `record_id` | INTEGER | да |  | id созданной записи |
| `animal_id` | INTEGER |  |  | животное |
| `reason` | TEXT | да |  | причина или основание |
| `user_id` | INTEGER | да | → `app_user.id` | пользователь |
| `created_at` | TEXT | да |  | когда создано (UTC) |
| `snapshot` | TEXT | да |  | полный снимок отменённых строк (JSON) |

### `fast_entry`

Записи, сделанные через «Быстрое внесение» (защита от повторной отправки).

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `user_id` | INTEGER | да | → `app_user.id` | пользователь |
| `request_id` | TEXT | да |  | идентификатор отправки формы: повтор не создаёт дубль |
| `animal_id` | INTEGER | да |  | животное |
| `scenario` | TEXT | да |  | сценарий быстрого внесения |
| `record_type` | TEXT | да |  | вид записи |
| `record_id` | INTEGER | да |  | id созданной записи |
| `audit_id` | INTEGER | да |  | строка журнала об этой записи |
| `summary` | TEXT | да |  | краткое описание |
| `created_at` | TEXT | да |  | когда создано (UTC) |

Уникально: (user_id, request_id).

### `group_entry`

Групповые операции: вакцинация или исследование группы.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `user_id` | INTEGER | да | → `app_user.id` | пользователь |
| `request_id` | TEXT | да |  | идентификатор отправки формы: повтор не создаёт дубль |
| `group_name` | TEXT | да |  | группа |
| `type` | TEXT | да |  | вид мероприятия |
| `date` | TEXT | да |  | дата события (ГГГГ-ММ-ДД) |
| `product` | TEXT |  |  | препарат или метод |
| `series` | TEXT |  |  | серия препарата |
| `created_at` | TEXT | да |  | когда создано (UTC) |

Уникально: (user_id, request_id).

### `group_entry_item`

Записи, созданные групповой операцией.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `entry_id` | INTEGER | да | → `group_entry.id` | групповая операция |
| `animal_id` | INTEGER | да |  | животное |
| `record_id` | INTEGER | да |  | id созданной записи |
| `audit_id` | INTEGER | да |  | строка журнала об этой записи |

### `passport_issue`

Выданные выписки из паспорта со снимком содержимого. Неизменяема.

| Поле | Тип | Обязательно | Связь | Смысл |
|---|---|---|---|---|
| `id` | INTEGER | да |  | первичный ключ |
| `number` | TEXT | да |  | номер выписки |
| `animal_id` | INTEGER | да |  | животное |
| `purpose` | TEXT | да |  | назначение |
| `recipient` | TEXT |  |  | кому выдана |
| `user_id` | INTEGER | да | → `app_user.id` | пользователь |
| `issued_by_name` | TEXT | да |  | кто выдал |
| `issued_role` | TEXT | да |  | его роль |
| `issued_at` | TEXT | да |  | когда выдана |
| `snapshot` | TEXT | да |  | содержимое на момент выдачи (JSON) |
| `checksum` | TEXT | да |  | SHA-256 содержимого |

Уникально: (number).

## Представления

| Представление | Назначение |
|---|---|
| `v_current_group` | Текущая группа: последнее перемещение; незакрытый госпиталь перекрывает его. |
| `v_passport` | Паспорт в одну строку: номера, группа, статус, лактация, полнота, критичные флаги. |
| `v_lactation` | Лактации: отёл, запуск, число замеров и средний удой. |
| `v_quarantine` | Строки файла, не загруженные в учёт и ещё не разобранные. |
| `v_timeline` | Все события животного одной лентой. |
