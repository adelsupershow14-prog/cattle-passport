'use strict';
// Весь текст из базы вставляется только как текстовые узлы (без innerHTML).

const $ = (s) => document.querySelector(s);
const state = { me: null, refs: null, render: 0 };
const ROLE_TITLES = {
  zootech: 'Зоотехник',
  vet: 'Ветврач',
  operator: 'Оператор',
  manager: 'Руководитель',
  admin: 'Консоль',
};

function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (key === 'class') node.className = value;
    else if (key === 'value') node.value = value;
    else node.setAttribute(key, value === true ? '' : value);
  }
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : String(child));
  }
  return node;
}

const NO_LINK = 'Нет связи с сервером. Проверьте, что программа запущена и есть сеть, затем повторите.';

async function api(path, { method = 'GET', body, raw } = {}) {
  const headers = { 'X-Requested-With': 'passport' };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (raw !== undefined) headers['Content-Type'] = 'application/octet-stream';
  let response, data;
  try {
    response = await fetch('/api' + path, { method, headers, body: raw ?? (body && JSON.stringify(body)) });
    data = (response.headers.get('content-type') || '').includes('json')
      ? await response.json()
      : await response.blob();
  } catch (e) {
    // сервер не отвечает или связь оборвалась: у каждого браузера свой текст ошибки по-английски
    throw Object.assign(new Error(NO_LINK), { offline: true });
  }
  if (response.status === 401 && state.me) {
    showLogin('Сессия завершена: войдите снова');
  }
  if (!response.ok) {
    const details = (data.details || []).join('\n');
    const message = data.error || (data.detail ? 'Неверный запрос' : response.statusText);
    throw new Error(details ? `${message}\n${details}` : message);
  }
  return data;
}

const can = (action) => state.me.allowed.includes(action);
const sees = (section) => state.me.sections.includes(section);
const qs = (o) => new URLSearchParams(Object.entries(o).filter(([, v]) => v !== '' && v != null)).toString();

function toast(text, bad) {
  const note = el('div', { class: bad ? 'bad' : null }, text);
  $('#toast').append(note);
  setTimeout(() => note.remove(), bad ? 8000 : 3500);
}

// ---------- общие элементы ----------

const SEVERITY = { critical: 'Критично', conflict: 'Конфликт', gap: 'Пробел', info: 'Инфо' };
const COMPLETE = { Полный: 'good', Неполный: 'gap', 'Требует разбора': 'conflict' };
const SOURCE = { import: 'Excel', manual: 'вручную', derived: 'восстановлено' };
const ENTITY = {
  animal: 'Карточка',
  animal_identifier: 'Номер',
  insemination: 'Осеменение',
  pregnancy_check: 'УЗИ',
  calving: 'Отёл',
  calving_calf: 'Телёнок',
  milk_test: 'Контрольная дойка',
  health_case: 'Болезнь',
  treatment: 'Лечение',
  vet_procedure: 'Ветмероприятие',
  movement: 'Перемещение',
  disposal: 'Выбытие',
  bull: 'Бык',
  setting: 'Настройка',
  decision: 'Решение разбора',
};
const ACTION = {
  insert: 'создано',
  update: 'исправлено',
  cancel: 'отменено (сторно)',
  void: 'аннулировано',
  rollback_delete: 'удалено откатом',
};
const CHANNEL = {
  ui: 'интерфейс',
  reversal: 'отмена записи',
  import: 'импорт',
  recalc: 'пересчёт',
  rollback: 'откат',
  api: 'API',
};
const DECISION = {
  new: 'не разобрано',
  clarify: 'требует уточнения',
  defer: 'ждёт специалиста',
  link: 'привязано',
  waive: 'флаг снят',
  reopen: 'флаг возвращён',
  merge: 'объединено',
};
const RESULT = {
  NEG: 'отрицательно',
  POS: 'ПОЛОЖИТЕЛЬНО',
  UNKNOWN: 'не определён',
  NA: '—',
  PREGNANT: 'стельная',
  OPEN: 'яловая',
};
const SEX = { F: 'самка', M: 'самец' };
const FIELD = {
  name: 'кличка',
  note: 'примечание',
  inj: 'ИНЖ',
  record_state: 'состояние карточки',
  breed_id: 'порода',
  date: 'дата',
  test_date: 'дата',
  milk_kg: 'удой, кг',
  from_group_id: 'откуда',
  to_group_id: 'куда',
  bull_id: 'бык',
  result: 'результат',
  valid_to: 'номер действует до',
  value: 'значение',
  comment: 'комментарий',
  action: 'решение',
  animal_id: 'животное (id)',
  source: 'источник',
  confirmed: 'подтверждено',
  key: 'ключ',
  milk_hold_until: 'запрет молока до',
  kind: 'вид',
  birth_date: 'дата рождения',
  sex: 'пол',
  dam_id: 'мать (id)',
  merged_into_id: 'объединено с (id)',
  origin: 'происхождение',
  diagnosis_id: 'диагноз',
  raw_text: 'запись',
  udder_quarter: 'четверть',
  drug: 'препарат',
  dose_text: 'доза',
  route: 'способ введения',
  course_days: 'курс, дней',
  milk_hold_days: 'ожидание по молоку, дней',
  vet: 'ветврач',
  milk_raw: 'удой (исходный)',
  fat_pct: 'жир, %',
  protein_pct: 'белок, %',
  scc: 'соматические клетки',
  dim_src: 'DIM',
  type: 'тип',
  reason: 'основание',
  act_no: 'акт №',
  live_weight_kg: 'живой вес, кг',
  weight_kg: 'вес, кг',
  alive: 'жив',
  inv_raw: 'инв. №',
  seq: 'порядковый №',
  calf_animal_id: 'телёнок (id)',
  lactation_no: 'лактация',
  lactation_no_src: 'лактация (исходная)',
  ease: 'ход отёла',
  retained_placenta: 'задержание последа',
  recovered_on: 'дата выздоровления',
  recovery_note: 'комментарий о выздоровлении',
  hold_override: 'назначенный конец ожидания',
  technician: 'техник',
  heat_method: 'выявление',
  sexed: 'семя с заданным полом',
  product: 'препарат / метод',
  series: 'серия',
  result_raw: 'результат (исходный)',
  raw_value: 'исходное значение',
  valid_from: 'номер действует с',
  voided_at: 'аннулировано',
  code: 'код',
  supplier: 'поставщик',
  country: 'страна',
};

const badge = (text, kind) => el('span', { class: 'badge ' + (kind || '') }, text);
const complete = (v) => badge(v, COMPLETE[v]);
const animalLink = (a) =>
  a &&
  el(
    'a',
    { href: `#/animal/${a.animal_id}` },
    [a.inv && `№ ${a.inv}`, a.name, !a.inv && a.inj].filter(Boolean).join(' ') || `id ${a.animal_id}`,
  );

function table(columns, rows, empty = 'Записей нет') {
  if (!rows.length) return el('p', { class: 'empty' }, empty);
  return el(
    'div',
    { class: 'scroll' },
    el(
      'table',
      {},
      el(
        'thead',
        {},
        el(
          'tr',
          {},
          columns.map(([title]) => el('th', {}, title)),
        ),
      ),
      el(
        'tbody',
        {},
        rows.map((r) =>
          el(
            'tr',
            {},
            columns.map(([, cell]) => el('td', {}, cell(r) ?? '—')),
          ),
        ),
      ),
    ),
  );
}

function pager(total, offset, limit, go) {
  return el(
    'div',
    { class: 'row pager' },
    el('button', { disabled: offset <= 0, onclick: () => go(Math.max(0, offset - limit)) }, '← Назад'),
    el('span', { class: 'muted' }, total ? `${offset + 1}–${Math.min(offset + limit, total)} из ${total}` : '0'),
    el('button', { disabled: offset + limit >= total, onclick: () => go(offset + limit) }, 'Вперёд →'),
  );
}

function control(f) {
  if (f.type === 'select') {
    const known = f.options.map((o) => String(Array.isArray(o) ? o[0] : o));
    const extra =
      f.value !== undefined && f.value !== null && f.value !== '' && !known.includes(String(f.value)) ? [f.value] : [];
    return el(
      'select',
      { name: f.name, required: f.required },
      el('option', { value: '' }, '— выберите —'),
      [...f.options, ...extra].map((o) => {
        const [value, label] = Array.isArray(o) ? o : [o, o];
        return el('option', { value, selected: String(value) === String(f.value ?? '') }, label);
      }),
    );
  }
  if (f.type === 'area') return el('textarea', { name: f.name, rows: 3, required: f.required }, f.value || '');
  if (f.type === 'checkbox') return el('input', { name: f.name, type: 'checkbox', checked: !!f.value });
  return el('input', {
    name: f.name,
    type: f.type || 'text',
    required: f.required,
    value: f.value ?? '',
    step: f.type === 'number' ? 'any' : null,
    max: f.max,
  });
}

/** Диалог с формой. submit(values) может бросить ошибку — она показывается в диалоге. */
function dialog(title, fields, submit, { note, button = 'Сохранить', done = 'Сохранено' } = {}) {
  const error = el('p', { class: 'error', role: 'alert' });
  const go = el('button', { class: 'primary', type: 'submit' }, button);
  const form = el(
    'form',
    {
      onsubmit: async (event) => {
        event.preventDefault();
        const values = {};
        for (const f of fields) {
          const input = form.elements[f.name];
          values[f.name] = f.type === 'checkbox' ? input.checked : input.value.trim();
        }
        go.disabled = true;
        error.textContent = '';
        try {
          await submit(values);
          box.close();
          toast(done);
          route();
        } catch (e) {
          error.textContent = e.message;
          go.disabled = false;
        }
      },
    },
    el('h2', {}, title),
    note && el('p', { class: 'muted small' }, note),
    el(
      'div',
      { class: 'fields' },
      fields.map((f) =>
        el(
          'label',
          { class: f.type === 'area' || f.wide ? 'wide' : null },
          f.label + (f.required ? ' *' : ''),
          control(f),
        ),
      ),
    ),
    error,
    el('div', { class: 'row' }, go, el('button', { type: 'button', onclick: () => box.close() }, 'Отмена')),
  );
  const box = el('dialog', { onclose: () => box.remove() }, form);
  document.body.append(box);
  box.showModal();
}

const decide = (title, path, extra, fields = [], note) =>
  dialog(
    title,
    [...fields, { name: 'comment', label: 'Комментарий (попадёт в журнал)', type: 'area', required: true }],
    (v) => api(path, { method: 'POST', body: { ...extra, ...v } }),
    { note },
  );

// ---------- дашборд ----------

function bars(items, href) {
  const max = Math.max(1, ...items.map((i) => i.count));
  return items.map((i) =>
    el(
      href ? 'a' : 'div',
      { class: 'bar', href: href && href(i), title: `${i.name}: ${i.count}` },
      el('span', {}, i.name),
      el('span', {}, el('i', { style: `width:${(100 * i.count) / max}%` })),
      el('span', {}, i.count),
    ),
  );
}

/*
 * Сводка по стаду. Все числа считает сервер: passport/service/queries.py, dashboard().
 * «Стадо» здесь — строки представления v_passport со статусом «в стаде» (нет действующей записи в disposal),
 * кроме спорных копий (animal.record_state = 'suspect_duplicate'). Оператору — только его участок и животные,
 * по которым он вносил записи.
 *
 * Животных в стаде        = count(*) по такому стаду.
 * Паспорт: полный / …     = то же стадо, сгруппированное по v_passport.completeness: «Требует разбора», если у
 *                           животного есть открытый флаг dq_issue уровня conflict; иначе «Неполный», если есть
 *                           уровня gap; иначе «Полный».
 * Положительные, молоко   = число строк dq_issue (status = 'open', severity = 'critical') стада с правилом
 *                           VT-01 или VT-03. Это счётчик флагов, а не животных.
 * Строки в карантине      = строки представления v_quarantine (import_row, не загруженные и не разобранные),
 *                           листы которых видны роли.
 * Спорные карточки        = count(*) из animal с record_state = 'suspect_duplicate'.
 * Строки «КОД · правило»  = count(DISTINCT animal_id) открытых флагов dq_issue этого правила в стаде.
 *                           Сами правила — passport/flags.py.
 * По группам              = стадо по v_passport.current_group (последнее перемещение из movement).
 * По статусам             = все животные: «в стаде» или вид выбытия disposal.type.
 * Не подтверждено настроек = настройки из settings_defaults.json без отметки setting.confirmed.
 * Даты журналов           = последняя дата в milk_test, health_case, vet_procedure (flags.reference_dates).
 */
async function dashboard() {
  const d = await api('/dashboard');
  const tile = (title, value, href, kind) =>
    el(
      'a',
      { class: 'card tile', href },
      kind ? badge(title, kind) : el('span', { class: 'muted' }, title),
      el('b', {}, value),
    );
  // сами списки критичных животных — на экране «Сегодня», здесь только счётчики
  const count = (rule) => d.critical.filter((c) => c.rule === rule).length;
  const reviews = state.me.pages.includes('review');
  const problemHref = (rule) =>
    reviews ? '#/review?' + qs({ tab: 'flags', rule }) : '#/animals?' + qs({ status: 'herd', rule });
  const links = [
    d.quarantine === undefined ? null : ['Строки в карантине', d.quarantine, '#/review'],
    d.suspect_cards === undefined ? null : ['Спорные карточки', d.suspect_cards, '#/review?tab=cards'],
    ...d.problems.map((p) => [`${p.rule} · ${p.title}`, p.animals, problemHref(p.rule)]),
  ].filter(Boolean);
  const mine = state.me.role === 'operator';
  return [
    el('h1', {}, mine ? 'Мой участок' : 'Картина по стаду'),
    mine
      ? el(
          'p',
          { class: 'muted' },
          `Участок: ${state.me.groups.join(', ') || 'не назначен'}. Видны животные участка и те, по которым вы вносили записи.`,
        )
      : null,
    el(
      'p',
      { class: 'muted small' },
      `Данные журналов: дойки на ${d.as_of.milk_test || '—'}, ветжурнал на ${d.as_of.health_case || '—'}, ветмероприятия на ${d.as_of.vet_procedure || '—'}. `,
      d.unconfirmed_settings
        ? el('a', { href: '#/settings' }, `Не подтверждено специалистами настроек: ${d.unconfirmed_settings}`)
        : null,
    ),
    el(
      'div',
      { class: 'grid' },
      tile(mine ? 'Животных' : 'Животных в стаде', d.herd, '#/animals?status=herd'),
      d.completeness
        ? ['Полный', 'Неполный', 'Требует разбора'].map((k) =>
            tile(
              `Паспорт: ${k.toLowerCase()}`,
              d.completeness[k] || 0,
              '#/animals?' + qs({ status: 'herd', completeness: k }),
              COMPLETE[k],
            ),
          )
        : null,
    ),
    el(
      'a',
      { class: 'card alert critical-link', href: '#/today' },
      badge(`Положительные исследования: ${count('VT-01')}`, 'critical'),
      badge(`Ожидание по молоку: ${count('VT-03')}`, 'critical'),
      el('span', {}, 'Списки — на экране «Сегодня» →'),
    ),
    links.length
      ? el(
          'div',
          { class: 'card links' },
          el('h2', {}, reviews ? 'Требуют разбора' : 'Требуют внимания'),
          el(
            'ul',
            {},
            links.map(([title, total, href]) => el('li', {}, el('a', { href }, title), el('b', {}, total))),
          ),
        )
      : null,
    el(
      'div',
      { class: 'two', style: 'margin-top:12px' },
      el(
        'div',
        { class: 'card' },
        el('h2', {}, 'По группам'),
        bars(d.groups, (g) => '#/animals?' + qs({ status: 'herd', group: g.name })),
      ),
      d.statuses ? el('div', { class: 'card' }, el('h2', {}, 'Все животные по статусам'), bars(d.statuses)) : null,
    ),
  ];
}

// ---------- поиск ----------

async function animals(_, params) {
  const f = Object.fromEntries(params);
  const offset = Number(f.offset || 0);
  const data = await api('/animals?' + qs({ ...f, limit: 50, offset }));
  const go = (changes) => {
    location.hash = '#/animals?' + qs({ ...f, offset: 0, ...changes });
  };
  const filter = (name, label, options) =>
    el(
      'select',
      { 'aria-label': label, onchange: (e) => go({ [name]: e.target.value }) },
      el('option', { value: '' }, label),
      options.map(([v, t]) => el('option', { value: v, selected: f[name] === v }, t)),
    );
  return [
    el('h1', {}, 'Стадо'),
    el(
      'div',
      { class: 'row' },
      el(
        'form',
        {
          onsubmit: (e) => {
            e.preventDefault();
            go({ q: e.target.q.value });
          },
        },
        el('input', { name: 'q', type: 'search', value: f.q || '', placeholder: 'ИНЖ, инв. № или кличка' }),
        ' ',
        el('button', { class: 'primary' }, 'Найти'),
      ),
      filter('status', 'Любой статус', [
        ['herd', 'В стаде'],
        ['gone', 'Выбыли'],
      ]),
      sees('completeness')
        ? filter(
            'completeness',
            'Любая полнота',
            Object.keys(COMPLETE).map((k) => [k, k]),
          )
        : null,
      filter(
        'group',
        'Любая группа',
        state.refs.groups.map((g) => [g, g]),
      ),
      filter(
        'rule',
        'Любой флаг',
        state.refs.rules.map((r) => [r.rule, `${r.rule} ${r.title}`]),
      ),
    ),
    table(
      [
        ['Животное', animalLink],
        ['ИНЖ', (r) => r.inj],
        ['Пол', (r) => SEX[r.sex]],
        ['Рождение', (r) => r.birth_date],
        ['Группа', (r) => r.current_group],
        ['Статус', (r) => r.status],
        [
          'Паспорт',
          (r) => [
            r.completeness ? complete(r.completeness) : null,
            ' ',
            r.has_critical ? badge('критичный флаг', 'critical') : null,
          ],
        ],
      ],
      data.items,
      'Ничего не найдено',
    ),
    pager(data.total, offset, 50, (o) => go({ offset: o })),
  ];
}

// ---------- паспорт ----------

function eventForm(kind, p) {
  const r = state.refs;
  const date = { name: 'date', label: 'Дата', type: 'date', required: true, value: r.today, max: r.today };
  const select = (name, label, options, required = true, value) => ({
    name,
    label,
    type: 'select',
    options,
    required,
    value,
  });
  const field = (name, label, type, required) => ({ name, label, type, required });
  const calf = (n) => [
    select(
      `sex${n}`,
      `Телёнок ${n}: пол`,
      [
        ['F', 'тёлочка'],
        ['M', 'бычок'],
      ],
      n === 1,
    ),
    field(`inv${n}`, `Телёнок ${n}: инв. №`),
    field(`weight${n}`, `Телёнок ${n}: вес, кг`, 'number'),
    { name: `dead${n}`, label: `Телёнок ${n}: не выжил`, type: 'checkbox' },
  ];
  return {
    insemination: [
      date,
      select(
        'bull_id',
        'Бык',
        r.bulls.map((b) => [b.id, `${b.code} ${b.name}`]),
      ),
      field('technician', 'Техник'),
      select('heat_method', 'Как выявили готовность', ['наблюдение', 'синхронизация'], false),
      field('sexed', 'Семя с заданным полом', 'checkbox'),
    ],
    pregnancy_check: [
      date,
      select(
        'insemination_id',
        'Осеменение',
        (p.inseminations || []).filter((i) => !(i.checks || []).length).map((i) => [i.id, `${i.date} ${i.bull_name}`]),
      ),
      select('result', 'Результат', [
        ['PREGNANT', 'стельная'],
        ['OPEN', 'яловая'],
      ]),
    ],
    calving: [
      date,
      select('ease', 'Ход отёла', ['лёгкий', 'с помощью', 'тяжёлый']),
      field('retained_placenta', 'Задержание последа', 'checkbox'),
      field('note', 'Примечание'),
      ...calf(1),
      ...calf(2),
    ],
    milk_test: [
      date,
      field('milk_kg', 'Удой за сутки, кг', 'number', true),
      field('fat_pct', 'Жир, %', 'number'),
      field('protein_pct', 'Белок, %', 'number'),
      field('scc', 'Соматические клетки, тыс./мл', 'number'),
    ],
    recovery: [
      { ...date, label: 'Дата выздоровления' },
      { name: 'hold_until', label: 'Конец ожидания по молоку (пусто — расчётный)', type: 'date' },
      field('confirm_shorter', 'Сокращаю ожидание осознанно', 'checkbox'),
      field('note', 'Комментарий'),
    ],
    health: [
      date,
      select('diagnosis', 'Диагноз', r.diagnoses),
      select('udder_quarter', 'Четверть вымени', ['п/л', 'п/п', 'з/л', 'з/п'], false),
      field('drug', 'Препарат', 'text', true),
      field('dose_text', 'Доза'),
      select('route', 'Способ введения', ['в/м', 'в/в', 'интрацистернально', 'местно', 'перорально'], false),
      field('course_days', 'Курс, дней', 'number', true),
      field('milk_hold_days', 'Ожидание по молоку, дней', 'number', true),
      field('vet', 'Ветврач'),
      field('note', 'Комментарий'),
    ],
    vet_procedure: [
      date,
      select('type', 'Мероприятие', r.procedure_types),
      field('product', 'Препарат / метод'),
      field('series', 'Серия'),
      select('result', 'Результат', [
        ['NEG', 'отрицательно'],
        ['POS', 'положительно'],
        ['UNKNOWN', 'не определён'],
        ['NA', 'не предусмотрен (вакцинация)'],
      ]),
    ],
    movement: [
      date,
      select('to_group', 'Куда (пусто — выписка из госпиталя)', r.groups, false),
      select('from_group', 'Откуда (пусто — текущая группа)', r.groups, false),
      field('reason', 'Основание'),
    ],
    disposal: [
      date,
      select('type', 'Вид выбытия', [...new Set([...r.disposal_types, 'продажа', 'гибель'])]),
      field('reason', 'Причина', 'text', true),
      field('live_weight_kg', 'Живой вес, кг', 'number'),
      field('act_no', 'Акт №', 'text', true),
    ],
  }[kind];
}

const EVENTS = {
  insemination: 'Осеменение',
  pregnancy_check: 'УЗИ',
  calving: 'Отёл',
  milk_test: 'Контрольная дойка',
  health: 'Болезнь и лечение',
  vet_procedure: 'Ветмероприятие',
  movement: 'Перемещение',
  disposal: 'Выбытие',
};
const FEMALE_EVENTS = ['insemination', 'pregnancy_check', 'calving', 'milk_test'];

function addEvent(kind, p) {
  const fields = [...eventForm(kind, p), { name: 'comment', label: 'Комментарий для журнала', type: 'area' }];
  dialog(`${EVENTS[kind]} — № ${p.animal.inv}`, fields, (v) => {
    if (kind === 'calving') {
      v.calves = [1, 2]
        .filter((n) => v[`sex${n}`])
        .map((n) => ({ sex: v[`sex${n}`], inv: v[`inv${n}`], weight_kg: v[`weight${n}`], alive: !v[`dead${n}`] }));
    }
    return api(`/animals/${p.animal.animal_id}/events/${kind}`, { method: 'POST', body: v });
  });
}

// поля исправления: подмножество формы добавления с теми же названиями
function editFields(kind, values) {
  const r = state.refs;
  const base =
    kind === 'calf'
      ? [
          {
            name: 'sex',
            label: 'Пол телёнка',
            type: 'select',
            options: [
              ['F', 'тёлочка'],
              ['M', 'бычок'],
            ],
            required: true,
          },
          { name: 'weight_kg', label: 'Вес, кг', type: 'number' },
        ]
      : kind === 'calving'
        ? [
            { name: 'date', label: 'Дата', type: 'date', required: true, max: r.today },
            {
              name: 'ease',
              label: 'Ход отёла',
              type: 'select',
              options: ['лёгкий', 'с помощью', 'тяжёлый'],
              required: true,
            },
            { name: 'lactation_no', label: '№ лактации', type: 'number', required: true },
            { name: 'retained_placenta', label: 'Задержание последа', type: 'checkbox' },
            { name: 'note', label: 'Примечание' },
          ]
        : eventForm(kind, { inseminations: [] }).filter((f) => f.name !== 'insemination_id');
  return base.map((f) => ({ ...f, value: values[f.name] ?? '' }));
}

async function editRecord(kind, id) {
  try {
    const record = await api(`/records/${kind}/${id}`);
    dialog(
      `Исправить: ${record.title.toLowerCase()}`,
      [
        ...editFields(kind, record.values),
        { name: 'reason', label: 'Причина исправления', type: 'area', required: true },
      ],
      (v) => api(`/records/${kind}/${id}`, { method: 'PATCH', body: { ...v, version: record.version } }),
      {
        note: record.author
          ? `Внёс: ${record.author}. Старые значения останутся в истории.`
          : 'Старые значения останутся в истории.',
      },
    );
  } catch (e) {
    toast(e.message, true);
  }
}

function cancelRecord(kind, id, label) {
  dialog(
    `Отменить запись: ${label}`,
    [{ name: 'reason', label: 'Причина отмены', type: 'area', required: true }],
    (v) => api(`/records/${kind}/${id}/cancel`, { method: 'POST', body: v }),
    {
      note: 'Запись перестанет учитываться. Её содержимое, автор отмены и причина сохранятся в истории.',
      button: 'Отменить запись',
      done: 'Запись отменена',
    },
  );
}

function actions(kind, r, label) {
  return el(
    'div',
    { class: 'row' },
    r.can_edit ? el('button', { onclick: () => editRecord(kind, r.record_id) }, 'Исправить') : null,
    r.can_cancel ? el('button', { onclick: () => cancelRecord(kind, r.record_id, label) }, 'Отменить') : null,
  );
}

const origin = (r) => [
  r.author || SOURCE[r.source],
  r.edited ? el('div', { class: 'small muted' }, 'исправлено') : null,
];
const records = (kind, columns, rows, label) =>
  table([...columns, ['Кто внёс', origin], ['', (r) => actions(kind, r, label(r))]], rows);

function editCard(p) {
  const a = p.animal;
  dialog(
    'Исправить карточку',
    [
      { name: 'name', label: 'Кличка', value: a.name },
      { name: 'inj', label: 'ИНЖ', value: a.inj },
      { name: 'breed', label: 'Порода', type: 'select', options: state.refs.breeds, value: a.breed },
      { name: 'note', label: 'Примечание', value: a.note },
      { name: 'reason', label: 'Причина исправления', type: 'area', required: true },
    ],
    (v) => api(`/animals/${a.animal_id}`, { method: 'PATCH', body: v }),
    { note: 'После ручной правки повторный импорт не перезапишет эти значения, а покажет конфликт.' },
  );
}

function historyTable(items, withAnimal) {
  return table(
    [
      ['Когда (UTC)', (r) => r.occurred_at],
      [
        'Кто',
        (r) => [
          r.user_name || r.login,
          el('div', { class: 'small muted' }, `${ROLE_TITLES[r.role] || r.role} · ${r.login} (id ${r.user_id})`),
        ],
      ],
      [
        'Что',
        (r) => [
          `${ENTITY[r.entity] || r.entity}: ${ACTION[r.action] || r.action}`,
          ' ',
          withAnimal && r.animal_id ? el('a', { href: `#/animal/${r.animal_id}` }, 'паспорт') : null,
        ],
      ],
      [
        'Изменения',
        (r) =>
          r.changes
            .filter((c) => c.new !== null || c.old !== null)
            .map((c) =>
              el(
                'div',
                { class: 'small' },
                `${FIELD[c.field] || c.field}: `,
                r.action === 'insert'
                  ? String(c.new)
                  : r.action === 'cancel' || r.action === 'rollback_delete'
                    ? String(c.old)
                    : `${c.old ?? '—'} → ${c.new ?? '—'}`,
              ),
            ),
      ],
      ['Основание', (r) => r.reason],
      [
        'Канал',
        (r) => [
          CHANNEL[r.channel] || r.channel,
          r.import_batch_id ? ` № ${r.import_batch_id}` : '',
          r.batch_status === 'rolled_back' ? ' (откатана)' : '',
        ],
      ],
    ],
    items,
    'Изменений нет',
  );
}

async function animal([id], params) {
  const p = await api(`/animals/${id}`);
  const a = p.animal;
  const content = el('div');
  const checks = (r) =>
    (r.checks || []).length
      ? r.checks.map((c) =>
          el('div', { class: 'row' }, `${c.date}: ${RESULT[c.result]}`, actions('pregnancy_check', c, `УЗИ ${c.date}`)),
        )
      : '—';
  const calves = (r) =>
    r.calves.map((c) =>
      el(
        'div',
        { class: 'row' },
        c.calf_animal_id ? el('a', { href: `#/animal/${c.calf_animal_id}` }, `№ ${c.inv_raw}`) : 'без номера',
        ` · ${SEX[c.sex]} · ${c.weight_kg ?? '?'} кг${c.alive ? '' : ' · не выжил'}`,
        actions('calf', c, `телёнок ${c.inv_raw || ''}`),
      ),
    );

  const all = {
    timeline: [
      'Хронология',
      p.in_zone,
      () =>
        table(
          [
            ['Дата', (r) => r.date],
            ['Событие', (r) => r.event],
            ['Подробности', (r) => r.details],
          ],
          p.timeline,
        ),
    ],
    repro: [
      'Осеменения и УЗИ',
      sees('repro'),
      () =>
        records(
          'insemination',
          [
            ['Дата', (r) => r.date],
            ['Бык', (r) => `${r.bull_code} ${r.bull_name}`],
            ['Семя с полом', (r) => (r.sexed ? 'да' : 'нет')],
            ['Техник', (r) => r.technician],
            ['Выявление', (r) => r.heat_method],
            ['УЗИ', checks],
          ],
          p.inseminations,
          (r) => `осеменение ${r.date} (вместе с его УЗИ)`,
        ),
    ],
    calving: [
      'Отёлы и телята',
      sees('calving'),
      () => [
        records(
          'calving',
          [
            ['Дата', (r) => r.date],
            ['Лактация', (r) => r.lactation_no],
            ['Ход', (r) => r.ease],
            ['Телята', calves],
            ['Примечание', (r) => r.note],
          ],
          p.calvings,
          (r) => `отёл ${r.date} (вместе с телятами, созданными этой записью)`,
        ),
        sees('pedigree')
          ? [
              // Потомство: число строк v_passport, где dam_id — это животное (мать записана в animal.dam_id).
              el('h2', {}, `Потомство (${p.offspring.length})`),
              table(
                [
                  ['Животное', animalLink],
                  ['Пол', (r) => SEX[r.sex]],
                  ['Рождение', (r) => r.birth_date],
                  ['Статус', (r) => r.status],
                ],
                p.offspring,
              ),
            ]
          : null,
      ],
    ],
    milk: [
      'Дойки по лактациям',
      sees('milk'),
      () =>
        p.lactations.length
          ? p.lactations.map((l) => [
              el('h2', {}, l.start_date ? `Лактация ${l.lactation_no ?? '?'} с ${l.start_date}` : 'Замеры без отёла'),
              el(
                'p',
                { class: 'muted small' },
                // Сводка лактации — представление v_lactation: замеров = count(*) из milk_test с этим calving_id;
                // средний удой = avg(milk_test.milk_kg), округлён до 0,1 (замеры без удоя в среднее не входят);
                // запуск = первое перемещение в «Сухостой» (movement) после отёла и до следующего.
                `Замеров: ${l.tests ?? l.milk.length} · средний удой: ${l.avg_milk_kg ?? '—'} кг · запуск: ${l.dry_off_date || '—'}`,
              ),
              records(
                'milk_test',
                [
                  ['Дата', (r) => r.test_date],
                  ['DIM', (r) => r.dim],
                  ['Удой, кг', (r) => r.milk_kg ?? `не определён (${r.milk_raw})`],
                  ['Жир, %', (r) => r.fat_pct],
                  ['Белок, %', (r) => r.protein_pct],
                  ['СК, тыс./мл', (r) => r.scc],
                ],
                l.milk,
                (r) => `дойка ${r.test_date}`,
              ),
            ])
          : el('p', { class: 'empty' }, 'Замеров нет'),
    ],
    health: [
      'Здоровье',
      sees('health'),
      () => [
        el('h2', {}, 'Болезни и лечение'),
        records(
          'health',
          [
            ['Дата', (r) => r.date],
            ['Диагноз', (r) => r.raw_text],
            ['Препарат', (r) => r.drug],
            ['Доза', (r) => r.dose_text],
            ['Курс', (r) => r.course_days],
            ['Молоко не сдавать до', (r) => r.milk_hold_until],
            ['Ветврач', (r) => r.vet],
            ['Комментарий', (r) => r.comment],
            [
              'Выздоровление',
              (r) =>
                r.recovered_on
                  ? el(
                      'div',
                      { class: 'row' },
                      r.recovered_on,
                      actions('recovery', r.recovery, `выздоровление ${r.recovered_on}`),
                    )
                  : 'не отмечено',
            ],
          ],
          p.health,
          (r) => `${r.raw_text} ${r.date}`,
        ),
        el('h2', {}, 'Исследования и вакцинации'),
        records(
          'vet_procedure',
          [
            ['Дата', (r) => r.date],
            ['Мероприятие', (r) => r.type],
            ['Препарат', (r) => r.product],
            ['Серия', (r) => r.series],
            ['Результат', (r) => (r.result === 'POS' ? badge(RESULT.POS, 'critical') : RESULT[r.result])],
          ],
          p.procedures,
          (r) => `${r.type} ${r.date}`,
        ),
      ],
    ],
    moves: [
      'Перемещения',
      sees('movement'),
      () =>
        records(
          'movement',
          [
            ['Дата', (r) => r.date],
            ['Откуда', (r) => r.from_group],
            ['Куда', (r) => r.to_group],
            ['Основание', (r) => r.reason],
          ],
          p.movements,
          (r) => `перемещение ${r.date}`,
        ),
    ],
    disposal: [
      'Выбытие',
      sees('disposal'),
      () =>
        p.disposal.length
          ? records(
              'disposal',
              [
                ['Дата', (r) => r.date],
                ['Вид', (r) => r.type],
                ['Причина', (r) => r.reason],
                ['Вес, кг', (r) => r.live_weight_kg],
                ['Акт №', (r) => r.act_no],
              ],
              p.disposal,
              (r) => `выбытие ${r.date}`,
            )
          : el('p', { class: 'empty' }, 'Животное в стаде'),
    ],
    history: [
      'История правок',
      true,
      () => {
        const box = el('div');
        const load = async (all) => {
          try {
            const h = await api(`/animals/${a.animal_id}/history?` + qs({ include_import: all, limit: 200 }));
            box.replaceChildren(
              el(
                'label',
                { class: 'row small' },
                el('input', { type: 'checkbox', checked: all, onchange: (e) => load(e.target.checked) }),
                // «Найдено» — число строк audit_log по этому животному, видимых роли (queries.history).
                `показывать записи импорта · найдено ${h.total}`,
              ),
              historyTable(h.items),
            );
          } catch (e) {
            toast(e.message, true);
          }
        };
        load(false);
        return box;
      },
    ],
  };
  const tabs = Object.fromEntries(
    Object.entries(all)
      .filter(([, t]) => t[1])
      .map(([k, t]) => [k, [t[0], t[2]]]),
  );
  const buttons = el('div', { class: 'tabs', role: 'tablist' });
  const show = (key) => {
    for (const b of buttons.children) b.setAttribute('aria-selected', String(b.dataset.key === key));
    content.replaceChildren(...[tabs[key][1]()].flat(Infinity));
    // страница могла уже смениться, пока она загружалась: тогда адрес не трогаем
    if (content.isConnected) history.replaceState(null, '', `#/animal/${a.animal_id}?tab=${key}`);
  };
  for (const [key, [title]] of Object.entries(tabs))
    buttons.append(el('button', { role: 'tab', 'data-key': key, onclick: () => show(key) }, title));

  const kinds = Object.keys(EVENTS).filter((k) => can(`event.${k}`) && (a.sex === 'F' || !FEMALE_EVENTS.includes(k)));
  const editable = a.record_state === 'active' || a.record_state === 'stub';
  const info = (pairs) =>
    el(
      'dl',
      {},
      pairs.map(([k, v]) => [el('dt', {}, k), el('dd', {}, v || '—')]),
    );
  const open = p.issues.filter((i) => i.status === 'open');
  const important = open.filter((i) => i.severity !== 'info');

  setTimeout(() => show(tabs[params.get('tab')] ? params.get('tab') : Object.keys(tabs)[0]));
  return [
    el(
      'h1',
      {},
      `№ ${a.inv ?? '—'} ${a.name || ''} `,
      a.completeness ? complete(a.completeness) : null,
      ' ',
      a.has_critical ? badge('Критичный флаг', 'critical') : null,
    ),
    p.in_zone
      ? null
      : el('p', { class: 'card' }, 'Животное вне вашего участка: показаны только ваши записи и критичные флаги.'),
    a.record_state === 'suspect_duplicate'
      ? el(
          'p',
          { class: 'card alert' },
          'Возможный дубль карточки. ',
          el('a', { href: '#/review?tab=cards' }, 'Разобрать'),
        )
      : null,
    el(
      'div',
      { class: 'row' },
      editable && kinds.length
        ? el(
            'select',
            {
              'aria-label': 'Добавить событие',
              onchange: (e) => {
                if (e.target.value) addEvent(e.target.value, p);
                e.target.value = '';
              },
            },
            el('option', { value: '' }, '+ Добавить событие…'),
            kinds.map((k) => el('option', { value: k }, EVENTS[k])),
          )
        : null,
      can('passport.issue') && a.record_state !== 'suspect_duplicate'
        ? el('button', { class: 'primary', onclick: () => documentDialog(a) }, 'Выписка для печати')
        : null,
      a.record_state !== 'merged' && can('animal.edit')
        ? el('button', { onclick: () => editCard(p) }, 'Исправить карточку')
        : null,
      a.record_state !== 'merged' && (a.inj || a.inv)
        ? el(
            'button',
            {
              onclick: () => {
                location.hash = `#/qr/${a.animal_id}`;
              },
            },
            'QR-код',
          )
        : null,
      !kinds.length
        ? el('span', { class: 'muted small' }, `Роль «${state.me.role_title}» не добавляет события этому животному`)
        : null,
    ),
    el(
      'div',
      { class: 'two', style: 'margin-top:12px' },
      el(
        'div',
        { class: 'card' },
        el('h2', {}, 'Сводка'),
        info([
          ['ИНЖ', a.inj],
          ['Инв. №', a.inv],
          ['Пол', SEX[a.sex]],
          ['Дата рождения', a.birth_date],
          ['Порода', a.breed],
          [
            'Статус',
            a.status === 'в стаде' ? a.status : [a.status, a.disposal_type, a.disposal_date].filter(Boolean).join(', '),
          ],
          ['Текущая группа', a.current_group],
          ['Лактация', a.lactation_no && `${a.lactation_no} (отёл ${a.last_calving})`],
          ['Карточка', a.record_state === 'stub' ? 'восстановлена из событий' : SOURCE[a.source]],
        ]),
      ),
      !sees('pedigree')
        ? null
        : el(
            'div',
            { class: 'card' },
            el('h2', {}, 'Происхождение'),
            info([
              ['Происхождение', a.origin],
              ['Мать', p.dam && animalLink(p.dam)],
              ['Отец (бык)', a.sire_code && `${a.sire_code} ${a.sire_name}`],
              ['Номер страны происхождения', a.foreign_no],
              ['Дата поступления', a.arrival_date],
              ['Примечание', a.note],
              [
                'Все номера',
                p.identifiers.map((i) =>
                  el('div', {}, `${i.kind}: ${i.value}${i.valid_to ? ` (до ${i.valid_to})` : ''}`),
                ),
              ],
            ]),
          ),
    ),
    el(
      'div',
      { class: 'card', style: 'margin-top:12px' },
      // Флаги — строки dq_issue этого животного (кроме закрытых, status = 'resolved') по правилам, видимым роли.
      // «Требуют внимания» = открытые с уровнем не info; остальные открытые — справочные.
      el('h2', {}, `Флаги: ${important.length} требуют внимания, ${open.length - important.length} справочных`),
      el(
        'details',
        { open: important.length > 0 && important.length <= 8 },
        el('summary', {}, 'Показать все'),
        table(
          [
            ['Уровень', (r) => badge(SEVERITY[r.severity], r.severity)],
            ['Код', (r) => r.rule],
            ['Описание', (r) => r.message],
            ['Решение', (r) => (r.status === 'waived' ? `снят: ${r.resolution}` : r.decision)],
            ['', (r) => issueButtons(r)],
          ],
          p.issues,
          'Замечаний нет',
        ),
      ),
    ),
    buttons,
    content,
  ];
}

// ---------- разбор ----------

function issueButtons(issue) {
  const owner = issue.rule.startsWith('VT-') ? 'review.waive_vet' : 'review.waive';
  const button = (action, label) =>
    el(
      'button',
      {
        onclick: () => decide(`${label}: ${issue.rule}`, `/issues/${issue.id}/decision`, { action }, [], issue.message),
      },
      label,
    );
  return el(
    'div',
    { class: 'row' },
    issue.status === 'open' && can('review.comment')
      ? [button('clarify', 'Уточнить'), button('defer', 'Отложить')]
      : null,
    can(owner) ? (issue.status === 'open' ? button('waive', 'Снять') : button('reopen', 'Вернуть')) : null,
  );
}

async function quarantineTab(f, go) {
  const offset = Number(f.offset || 0);
  const data = await api('/quarantine?' + qs({ state: f.state, limit: 25, offset }));
  const vetSheets = ['Ветжурнал', 'Ветмероприятия'];
  return [
    el(
      'div',
      { class: 'row' },
      el(
        'select',
        { 'aria-label': 'Состояние', onchange: (e) => go({ state: e.target.value, offset: 0 }) },
        [
          ['', 'Все состояния'],
          ['new', 'Не разобраны'],
          ['clarify', 'Требуют уточнения'],
          ['defer', 'Ждут специалиста'],
        ].map(([v, t]) => el('option', { value: v, selected: (f.state || '') === v }, t)),
      ),
    ),
    data.items.length
      ? data.items.map((r) => {
          const path = `/quarantine/${r.row_id}/decision`;
          const mayLink = r.linkable && can(vetSheets.includes(r.sheet) ? 'review.link_vet' : 'review.link');
          const link = (c) =>
            decide(
              `Привязать к № ${c.inv}`,
              path,
              { action: 'link', animal_id: c.animal_id },
              [],
              `${r.sheet}, строка ${r.row_no}. Запись будет создана в паспорте. Строка не вернётся в карантин, но созданную запись можно отменить.`,
            );
          return el(
            'div',
            { class: 'card', style: 'margin-top:10px' },
            el(
              'div',
              { class: 'row' },
              el('b', {}, `${r.sheet}, строка ${r.row_no}`),
              badge(DECISION[r.state], r.state === 'new' ? 'conflict' : 'gap'),
              el('span', { class: 'muted small' }, r.message),
            ),
            el(
              'p',
              {},
              Object.entries(r.raw)
                .filter(([, v]) => v !== null)
                .map(([k, v]) => `${k}: ${v}`)
                .join(' · '),
            ),
            r.decision
              ? el(
                  'p',
                  { class: 'small muted' },
                  `${r.decision.login}, ${r.decision.created_at}: ${r.decision.comment}`,
                )
              : null,
            r.candidates.length
              ? el(
                  'details',
                  { open: r.candidates.length <= 5 },
                  el('summary', {}, `Кандидаты: ${r.candidates.length}`),
                  table(
                    [
                      ['Животное', animalLink],
                      ['ИНЖ', (c) => c.inj],
                      ['Группа', (c) => c.current_group],
                      ['Лактация', (c) => c.lactation_no],
                      ['Рождение', (c) => c.birth_date],
                      ['', (c) => (mayLink ? el('button', { onclick: () => link(c) }, 'Привязать') : null)],
                    ],
                    r.candidates,
                  ),
                )
              : el('p', { class: 'muted small' }, 'Кандидатов нет'),
            el(
              'div',
              { class: 'row', style: 'margin-top:8px' },
              mayLink
                ? el(
                    'button',
                    {
                      onclick: () =>
                        decide(
                          'Привязать по номеру',
                          path,
                          { action: 'link' },
                          [
                            {
                              name: 'animal_id',
                              label: 'ID животного (из адреса паспорта)',
                              type: 'number',
                              required: true,
                            },
                          ],
                          'Отменить привязку можно отменой созданной записи в паспорте; строка в карантин не вернётся.',
                        ),
                    },
                    'Другое животное…',
                  )
                : null,
              can('review.comment')
                ? [
                    el(
                      'button',
                      { onclick: () => decide('Требует уточнения', path, { action: 'clarify' }) },
                      'Требует уточнения',
                    ),
                    el(
                      'button',
                      { onclick: () => decide('Оставить до решения специалиста', path, { action: 'defer' }) },
                      'Оставить специалисту',
                    ),
                  ]
                : null,
            ),
          );
        })
      : el('p', { class: 'empty' }, 'Строк в карантине нет'),
    pager(data.total, offset, 25, (o) => go({ offset: o })),
  ];
}

async function cardsTab() {
  const data = await api('/duplicates');
  const describe = (c) =>
    el(
      'div',
      {},
      animalLink(c),
      el('div', { class: 'small' }, `${c.inj} · ${SEX[c.sex]} · ${c.birth_date} · ${c.status}`),
      el(
        'div',
        { class: 'small muted' },
        // Связанные записи: сколько строк в каждой таблице учёта ссылается на карточку (review.py, _card).
        'Связанных записей: ' +
          (Object.entries(c.linked)
            .map(([k, v]) => `${ENTITY[k] || k} ${v}`)
            .join(', ') || 'нет'),
      ),
    );
  return [
    el('h2', {}, 'Возможные дубли (повтор ИНЖ)'),
    table(
      [
        [
          'Спорная карточка',
          (r) => [describe(r.suspect), el('div', { class: 'small' }, `пометка: ${r.suspect.note || '—'}`)],
        ],
        ['Основная', (r) => r.originals.map(describe)],
        ['Решение', (r) => r.decision && `${DECISION[r.decision.action]}: ${r.decision.comment} (${r.decision.login})`],
        [
          '',
          (r) => {
            const path = `/duplicates/${r.suspect.animal_id}/decision`;
            return el(
              'div',
              { class: 'row' },
              can('review.merge')
                ? r.originals.map((o) =>
                    el(
                      'button',
                      {
                        onclick: () =>
                          decide(
                            `Объединить с № ${o.inv}`,
                            path,
                            { action: 'merge', into_id: o.animal_id },
                            [],
                            'Спорная карточка перестанет участвовать в учёте. Отмены в интерфейсе нет.',
                          ),
                      },
                      `Это дубль № ${o.inv}`,
                    ),
                  )
                : null,
              can('review.comment')
                ? [
                    el(
                      'button',
                      { onclick: () => decide('Требует уточнения', path, { action: 'clarify' }) },
                      'Уточнить',
                    ),
                    el(
                      'button',
                      { onclick: () => decide('Оставить специалисту', path, { action: 'defer' }) },
                      'Отложить',
                    ),
                  ]
                : null,
              el('span', { class: 'small muted' }, 'Если это разные животные — исправьте ИНЖ в паспорте.'),
            );
          },
        ],
      ],
      data.items,
      'Спорных карточек нет',
    ),
    el('h2', {}, 'Полные повторы строк Реестра (объединены при импорте)'),
    table(
      [
        ['Строка файла', (r) => r.row_no],
        ['Карточка', (r) => el('a', { href: `#/animal/${r.animal_id}` }, 'паспорт')],
      ],
      data.exact,
    ),
  ];
}

async function flagsTab(f, go) {
  const rule = f.rule || (state.refs.rules.some((r) => r.rule === 'MV-01') ? 'MV-01' : 'VT-01');
  const status = f.status || 'open';
  const offset = Number(f.offset || 0);
  const data = await api('/issues?' + qs({ rule, status, limit: 50, offset }));
  const select = (name, value, options) =>
    el(
      'select',
      { 'aria-label': name, onchange: (e) => go({ [name]: e.target.value, offset: 0 }) },
      options.map(([v, t]) => el('option', { value: v, selected: v === value }, t)),
    );
  return [
    el(
      'div',
      { class: 'row' },
      select(
        'rule',
        rule,
        state.refs.rules.map((r) => [r.rule, `${r.rule} ${r.title}`]),
      ),
      select('status', status, [
        ['open', 'Открытые'],
        ['waived', 'Снятые вручную'],
      ]),
    ),
    table(
      [
        ['Животное', (r) => (r.animal_id ? animalLink(r) : '—')],
        ['Статус', (r) => r.animal_status],
        ['Уровень', (r) => badge(SEVERITY[r.severity], r.severity)],
        ['Описание', (r) => r.message],
        ['Решение', (r) => r.decision && `${DECISION[r.decision.action]}: ${r.decision.comment} (${r.decision.login})`],
        ['', issueButtons],
      ],
      data.items,
    ),
    pager(data.total, offset, 50, (o) => go({ offset: o })),
  ];
}

async function review(_, params) {
  const f = Object.fromEntries(params);
  const tab = f.tab || 'quarantine';
  const go = (changes) => {
    location.hash = '#/review?' + qs({ ...f, ...changes });
  };
  const tabs = {
    quarantine: ['Карантин импорта', quarantineTab],
    ...(can('review.cards') ? { cards: ['Спорные карточки', cardsTab] } : {}),
    flags: ['Флаги и разрывы перемещений', flagsTab],
  };
  return [
    el('h1', {}, 'Разбор карантина и конфликтов'),
    el(
      'div',
      { class: 'tabs' },
      Object.entries(tabs).map(([k, [t]]) =>
        el(
          'button',
          {
            'aria-selected': String(k === tab),
            onclick: () => {
              location.hash = `#/review?tab=${k}`;
            },
          },
          t,
        ),
      ),
    ),
    await (tabs[tab] || tabs.quarantine)[1](f, go),
  ];
}

// ---------- импорт ----------

const COUNTS = [
  ['rows', 'строк'],
  ['inserted', 'новых'],
  ['updated', 'изменено'],
  ['unchanged', 'без изм.'],
  ['merged', 'объедин.'],
  ['conflict', 'конфликт'],
  ['quarantine', 'карантин'],
];
// Счётчики импорта: строки таблицы import_row, сгруппированные по листу и статусу (inserted, updated,
// unchanged, merged, conflict, quarantine). «Строк» — сумма всех статусов листа.
const sheetTable = (sheets) =>
  table(
    [
      ['Лист', (r) => r[0]],
      ...COUNTS.map(([k, t]) => [
        t,
        (r) => r[1][k] ?? (k === 'rows' ? Object.values(r[1]).reduce((a, b) => a + b, 0) : 0),
      ]),
    ],
    Object.entries(sheets),
  );

async function imports() {
  const data = await api('/imports');
  const out = el('div');
  let file = null;
  const send = async (commit, button) => {
    button.disabled = true;
    out.replaceChildren(el('p', { class: 'muted' }, 'Обработка файла… Для полной книги это около полуминуты.'));
    try {
      const r = await api('/imports?' + qs({ filename: file.name, commit }), { method: 'POST', raw: file });
      if (commit) {
        toast(`Загрузка № ${r.batch} применена`);
        route();
        return;
      }
      const apply = el('button', { class: 'primary', onclick: () => send(true, apply) }, 'Применить эту загрузку');
      out.replaceChildren(
        el(
          'div',
          { class: 'card' },
          el('h2', {}, 'Предпросмотр: в базу пока ничего не записано'),
          r.already_loaded_batch
            ? el('p', {}, badge(`Этот файл уже загружен партией № ${r.already_loaded_batch}`, 'gap'))
            : null,
          sheetTable(r.sheets),
          el('h2', {}, 'Как изменятся флаги'),
          table(
            [
              ['Флаг', (x) => `${x[0]} ${state.refs.rules.find((y) => y.rule === x[0])?.title || ''}`],
              // Изменение флагов: на сколько станет больше или меньше открытых строк dq_issue по правилу после загрузки.
              ['Изменение', (x) => (x[1] > 0 ? '+' : '') + x[1]],
            ],
            Object.entries(r.flag_changes),
            'Без изменений',
          ),
          el('h2', {}, `Карантин и конфликты: ${r.quarantine_total}`),
          el(
            'details',
            {},
            el('summary', {}, 'Показать (до 200)'),
            table(
              [
                ['Лист', (x) => x[0]],
                ['Строка', (x) => x[1]],
                ['Причина', (x) => x[3]],
              ],
              r.quarantine,
            ),
          ),
          el('div', { class: 'row', style: 'margin-top:10px' }, apply),
        ),
      );
    } catch (e) {
      out.replaceChildren(el('p', { class: 'error' }, e.message));
    }
    button.disabled = false;
  };
  const preview = el(
    'button',
    { class: 'primary', disabled: true, onclick: () => send(false, preview) },
    'Предпросмотр',
  );

  const download = async (id) => {
    try {
      const blob = await api(`/imports/${id}/errors.csv`);
      const link = el('a', { href: URL.createObjectURL(blob), download: `batch-${id}-errors.csv` });
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    } catch (e) {
      toast(e.message, true);
    }
  };
  const rollback = async (b, button) => {
    button.disabled = true;
    try {
      const r = await api(`/imports/${b.id}/rollback`, { method: 'POST', body: { dry_run: true } });
      const summary = Object.entries(r.changes)
        .map(([k, v]) => `${ENTITY[k] || k}: удалить ${v.deleted}, восстановить ${v.restored}`)
        .join('; ');
      dialog(
        `Откат загрузки № ${b.id}`,
        [{ name: 'reason', label: 'Причина отката', type: 'area', required: true }],
        (v) => api(`/imports/${b.id}/rollback`, { method: 'POST', body: { dry_run: false, reason: v.reason } }),
        { note: summary || 'Эта загрузка не меняла данные: будет только помечена откатанной.', button: 'Откатить' },
      );
    } catch (e) {
      toast(e.message, true);
    }
    button.disabled = false;
  };

  return [
    el('h1', {}, 'Импорт из Excel'),
    can('import.run')
      ? el(
          'div',
          { class: 'card' },
          el(
            'div',
            { class: 'row' },
            el('input', {
              type: 'file',
              accept: '.xlsx',
              onchange: (e) => {
                file = e.target.files[0];
                preview.disabled = !file;
                out.replaceChildren();
              },
            }),
            preview,
          ),
          el(
            'p',
            { class: 'muted small' },
            'Нужна книга с теми же листами и колонками. Строки, пропавшие из файла, из базы не удаляются.',
          ),
        )
      : el('p', { class: 'muted' }, 'Загружает файлы зоотехник; откатить партию могут зоотехник и руководитель.'),
    out,
    el('h2', {}, 'Партии импорта'),
    data.items.length
      ? data.items.map((b) =>
          el(
            'div',
            { class: 'card', style: 'margin-top:10px' },
            el(
              'div',
              { class: 'row' },
              el('b', {}, `№ ${b.id} · ${b.file_name}`),
              badge(b.status === 'committed' ? 'применена' : 'откатана', b.status === 'committed' ? 'good' : ''),
              el('span', { class: 'muted small' }, `${b.created_at} UTC · ${b.login}`),
            ),
            el('p', {}, COUNTS.map(([k, t]) => `${t}: ${b.total[k] || 0}`).join(' · ')),
            b.status === 'rolled_back'
              ? el(
                  'p',
                  { class: 'small muted' },
                  `Откатил ${b.rolled_back_login}, ${b.rolled_back_at}: ${b.rollback_reason}`,
                )
              : null,
            el('details', {}, el('summary', {}, 'По листам'), sheetTable(b.sheets)),
            el(
              'div',
              { class: 'row', style: 'margin-top:8px' },
              el('button', { onclick: () => download(b.id) }, 'Скачать ошибки (CSV)'),
              b.status === 'committed' && can('import.rollback')
                ? el('button', { onclick: (e) => rollback(b, e.target) }, 'Откатить…')
                : null,
            ),
          ),
        )
      : el('p', { class: 'empty' }, 'Загрузок ещё не было'),
  ];
}

// ---------- журнал, настройки, аналитика ----------

async function journal(_, params) {
  const f = Object.fromEntries(params);
  const offset = Number(f.offset || 0);
  const data = await api('/audit?' + qs({ channel: f.channel, entity: f.entity, author: f.author, limit: 50, offset }));
  const go = (c) => {
    location.hash = '#/journal?' + qs({ ...f, offset: 0, ...c });
  };
  const select = (name, label, map) =>
    el(
      'select',
      { 'aria-label': label, onchange: (e) => go({ [name]: e.target.value }) },
      el('option', { value: '' }, label),
      Object.entries(map).map(([v, t]) => el('option', { value: v, selected: f[name] === v }, t)),
    );
  return [
    el('h1', {}, 'Журнал изменений'),
    el(
      'p',
      { class: 'muted small' },
      can('audit.all') ? 'Виден весь журнал.' : 'Видны ваши записи и разделы вашей роли.',
      ' Записи импорта показываются при выборе канала «импорт».',
    ),
    el(
      'div',
      { class: 'row' },
      select('author', 'Все авторы', { me: 'Только мои' }),
      select('channel', 'Без импорта', CHANNEL),
      select('entity', 'Все разделы', ENTITY),
    ),
    historyTable(data.items, true),
    pager(data.total, offset, 50, (o) => go({ offset: o })),
  ];
}

const AUTH_EVENT = {
  login: 'вход',
  logout: 'выход',
  login_failed: 'неудачный вход',
  user_created: 'создан пользователь',
  user_updated: 'изменён пользователь',
  password_changed: 'смена пароля',
  password_reset: 'сброс пароля',
};

async function usersPage() {
  // Активность за 30 дней (users.py, activity()): по audit_log с каналом ui или reversal считаются действия
  // insert («создано»), update («исправлено») и cancel («отменено») каждого пользователя; «последний вход» —
  // последняя запись auth_event с event = 'login'. Загрузки из Excel сюда не входят.
  const [data, activity] = [await api('/users'), await api('/activity')];
  const groupFields = (selected) =>
    data.groups.map((g, i) => ({
      name: `g${i}`,
      label: `Участок: ${g}`,
      type: 'checkbox',
      value: selected.includes(g),
    }));
  const groupsOf = (v) => data.groups.filter((_, i) => v[`g${i}`]);
  const roles = Object.entries(ROLE_TITLES).filter(([k]) => k !== 'admin');
  const create = () =>
    dialog(
      'Новый пользователь',
      [
        { name: 'full_name', label: 'ФИО', required: true },
        { name: 'login', label: 'Логин (латиницей)', required: true },
        { name: 'password', label: 'Пароль, от 8 символов', type: 'password', required: true },
        { name: 'role', label: 'Роль', type: 'select', options: roles, required: true },
        ...groupFields([]),
      ],
      (v) =>
        api('/users', {
          method: 'POST',
          body: { full_name: v.full_name, login: v.login, password: v.password, role: v.role, groups: groupsOf(v) },
        }),
      { note: 'Участки ограничивают только оператора.' },
    );
  const edit = (u) =>
    dialog(
      `Пользователь ${u.login}`,
      [
        { name: 'full_name', label: 'ФИО', value: u.full_name, required: true },
        ...(u.is_demo
          ? []
          : [
              { name: 'role', label: 'Роль', type: 'select', options: roles, value: u.role, required: true },
              { name: 'password', label: 'Новый пароль (пусто — не менять)', type: 'password' },
            ]),
        { name: 'is_active', label: 'Учётная запись активна', type: 'checkbox', value: u.is_active },
        ...groupFields(u.groups),
        { name: 'reason', label: 'Причина изменения', type: 'area', required: true },
      ],
      (v) =>
        api(`/users/${u.id}`, {
          method: 'PATCH',
          body: {
            full_name: v.full_name,
            is_active: v.is_active,
            groups: groupsOf(v),
            reason: v.reason,
            ...(u.is_demo ? {} : { role: v.role, password: v.password || null }),
          },
        }),
      { note: 'Смена роли, участка, пароля или отключение завершают сессии пользователя.' },
    );
  return [
    el('h1', {}, 'Пользователи и активность'),
    data.readonly
      ? el('p', { class: 'card' }, data.readonly)
      : el('div', { class: 'row' }, el('button', { class: 'primary', onclick: create }, '+ Пользователь')),
    el('h2', {}, 'Учётные записи'),
    table(
      [
        ['ФИО', (u) => u.full_name],
        ['Логин', (u) => [u.login, u.is_demo ? el('span', { class: 'small muted' }, ' демо') : null]],
        ['Роль', (u) => u.role_title],
        ['Участки', (u) => u.groups.join(', ')],
        [
          'Статус',
          (u) =>
            badge(
              u.is_active ? (u.has_password ? 'активен' : 'нет пароля') : 'отключён',
              u.is_active && u.has_password ? 'good' : 'gap',
            ),
        ],
        ['', (u) => (data.readonly ? '' : el('button', { onclick: () => edit(u) }, 'Изменить'))],
      ],
      data.items,
    ),
    el('h2', {}, 'Активность за 30 дней'),
    table(
      [
        ['Сотрудник', (r) => el('a', { href: '#/journal?' + qs({ author: r.login }) }, r.full_name)],
        ['Роль', (r) => ROLE_TITLES[r.role]],
        ['Создано', (r) => r.created || 0],
        ['Исправлено', (r) => r.updated || 0],
        ['Отменено', (r) => r.cancelled || 0],
        ['Последнее изменение (UTC)', (r) => r.last_change],
        ['Последний вход (UTC)', (r) => r.last_login],
      ],
      activity.staff,
    ),
    el('h2', {}, 'Журнал доступа (последние 100)'),
    table(
      [
        ['Когда (UTC)', (r) => r.occurred_at],
        ['Логин', (r) => r.login],
        ['Событие', (r) => AUTH_EVENT[r.event] || r.event],
        ['Кем', (r) => r.by_login],
        ['Подробности', (r) => r.details],
      ],
      activity.events,
    ),
  ];
}

async function settingsPage() {
  const data = await api('/settings');
  const groups = {};
  for (const s of data.items) (groups[s.group] ||= []).push(s);
  const shown = (s) => (s.type === 'bool' ? (s.value ? 'да' : 'нет') : (s.value ?? 'не задана'));
  const edit = (s) =>
    dialog(
      s.label,
      [
        s.type === 'bool'
          ? { name: 'value', label: 'Включено', type: 'checkbox', value: s.value }
          : {
              name: 'value',
              label: 'Значение',
              type: s.type === 'date' ? 'date' : 'number',
              value: s.value,
              required: s.type !== 'date',
            },
        { name: 'confirmed', label: 'Подтверждаю как специалист', type: 'checkbox', value: s.confirmed },
        { name: 'reason', label: 'Основание (приказ, инструкция, решение)', type: 'area', required: true },
      ],
      (v) =>
        api(`/settings/${encodeURIComponent(s.key)}`, {
          method: 'PUT',
          body: { ...v, value: s.type === 'int' || s.type === 'number' ? Number(v.value) : v.value },
        }),
      { note: 'После сохранения флаги и расчётные значения пересчитываются.' },
    );
  return [
    el('h1', {}, 'Настройки и правила расчёта'),
    el(
      'p',
      { class: 'muted' },
      'Значения по умолчанию — предположения. Пока они не подтверждены, считайте результаты предварительными.',
    ),
    Object.entries(groups).map(([name, items]) => [
      el('h2', {}, name),
      table(
        [
          ['Правило', (s) => s.label],
          ['Значение', shown],
          [
            'Состояние',
            (s) =>
              !s.confirm
                ? null
                : s.confirmed
                  ? badge('подтверждено', 'good')
                  : badge(`требует подтверждения: ${s.owner === 'vet' ? 'ветслужба' : 'зоотехник'}`, 'gap'),
          ],
          ['', (s) => (s.editable ? el('button', { onclick: () => edit(s) }, 'Изменить') : null)],
        ],
        items,
      ),
    ]),
  ];
}

/** Деньги считаются в браузере: цену вводит пользователь, она запоминается только на этом устройстве. */
// Сумма = введённая цена × litres. litres присылает отчёт по маститу (analytics/mastitis.py): для каждой коровы
// дни ожидания по молоку (treatment.milk_hold_until) в период лактации × её средний удой (milk_test.milk_kg).
function moneyCalculator({ litres, label }) {
  let saved = '';
  try {
    saved = localStorage.getItem('milk-price') || '';
  } catch (e) {
    /* без памяти */
  }
  const out = el('strong', { role: 'status' });
  const show = (value) => {
    const price = Number(value);
    out.textContent =
      price > 0
        ? `≈ ${Math.round(price * litres).toLocaleString('ru-RU')} ₸ за период`
        : 'Введите цену, чтобы увидеть сумму';
  };
  const price = el('input', {
    type: 'number',
    min: '0',
    step: 'any',
    inputmode: 'decimal',
    value: saved,
    oninput: (e) => {
      try {
        localStorage.setItem('milk-price', e.target.value);
      } catch (err) {
        /* без памяти */
      }
      show(e.target.value);
    },
  });
  show(saved);
  return el('div', { class: 'card row money' }, el('label', { class: 'row' }, label, price), out);
}

// ---------- меню ----------

const enters = () => state.me.allowed.some((a) => a.startsWith('event.')); // роль вносит события
const navLinks = () => document.querySelectorAll('#nav a');

/** Редкие разделы лежат в «Ещё»; у оператора и руководителя журнал — основная вкладка. */
function arrangeNav(me) {
  const journal = $('#nav a[data-page="journal"]');
  if (['operator', 'manager'].includes(me.role)) $('#nav').insertBefore(journal, $('#more'));
  else $('#more div').insertBefore(journal, $('#more a[data-page="settings"]'));
  for (const a of navLinks()) {
    const page = a.dataset.page;
    a.hidden = !me.pages.includes(page) || (page === 'fast' && !enters());
  }
  $('#more').hidden = ![...document.querySelectorAll('#more a')].some((a) => !a.hidden);
}

/** Какая вкладка меню соответствует адресу. */
function navKey(name) {
  if (['', 'dashboard', 'animals', 'animal', 'document', 'qr', 'scan'].includes(name)) return 'animals';
  if (name === 'fast' || name === 'group') return enters() ? 'fast' : 'journal';
  if (name === 'report') return 'analytics';
  return name;
}

function markNav(name) {
  const key = navKey(name);
  for (const a of navLinks()) {
    a.classList.toggle('active', a.dataset.page === key);
    if (a.dataset.page === key) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  }
  $('#more summary').classList.toggle('active', !!$('#more a.active'));
}

/** Переключатель внутри объединённых разделов. */
function sectionSwitch(name) {
  let items = null;
  if (['', 'dashboard', 'animals'].includes(name))
    items = [
      ['animals', 'Список', '#/animals'],
      ['dashboard', 'Сводка', '#/'],
    ];
  else if (can('record.cancel_any') && ['journal', 'fast', 'group'].includes(name)) {
    items = [
      ['journal', 'Все изменения', '#/journal'],
      ['fast', 'Быстрые записи', '#/fast'],
      ['group', 'Групповые операции', '#/group'],
    ];
  } else if (['fast', 'group'].includes(name) && enters() && state.me.pages.includes('group')) {
    items = [
      ['fast', 'Одно животное', '#/fast'],
      ['group', 'Группа', '#/group'],
    ];
  }
  const current = name || 'dashboard';
  return (
    items &&
    el(
      'div',
      { class: 'switch' },
      items.map(([key, title, href]) =>
        el(
          'a',
          { href, class: key === current ? 'active' : null, 'aria-current': key === current ? 'page' : null },
          title,
        ),
      ),
    )
  );
}

function setupMenus() {
  const close = (except) =>
    document.querySelectorAll('details.menu[open]').forEach((m) => {
      if (m !== except) m.open = false;
    });
  document.addEventListener('click', (e) => {
    const menu = e.target.closest('details.menu');
    close(e.target.closest('a, button') ? null : menu); // выбор пункта или щелчок мимо закрывает меню
  });
  document.addEventListener('keydown', (e) => {
    const open = e.key === 'Escape' && $('details.menu[open]');
    if (open) {
      close();
      open.querySelector('summary').focus();
    }
  });
}

// ---------- вход ----------

function setHeader(visible) {
  for (const id of ['#nav', '#search', '#account', '#fab']) $(id).hidden = !visible;
  document.querySelectorAll('details.menu').forEach((m) => {
    m.open = false;
  });
  document.body.classList.toggle('has-fab', visible);
}

async function showLogin(message) {
  state.me = null;
  state.refs = null;
  state.fast = null;
  state.render += 1;
  document.querySelectorAll('dialog').forEach((d) => d.close());
  setHeader(false);
  const error = el('p', { class: 'error', role: 'alert' }, message || '');
  const login = el('input', { name: 'login', required: true, autocomplete: 'username' });
  const password = el('input', {
    name: 'password',
    type: 'password',
    required: true,
    autocomplete: 'current-password',
  });
  const demo = el('div');
  const form = el(
    'form',
    {
      class: 'card login',
      onsubmit: async (e) => {
        e.preventDefault();
        error.textContent = '';
        try {
          const me = await api('/auth/login', {
            method: 'POST',
            body: { login: login.value, password: password.value },
          });
          await signedIn(me);
        } catch (err) {
          error.textContent = err.message;
        }
      },
    },
    el('h1', {}, 'Вход'),
    el(
      'div',
      { class: 'fields' },
      el('label', { class: 'wide' }, 'Логин', login),
      el('label', { class: 'wide' }, 'Пароль', password),
    ),
    error,
    el('button', { class: 'primary', type: 'submit' }, 'Войти'),
    demo,
  );
  $('#main').replaceChildren(form);
  try {
    const accounts = await api('/auth/demo');
    if (accounts.length) {
      demo.replaceChildren(
        el('h2', {}, 'Демо-аккаунты'),
        el('p', { class: 'muted small' }, 'Кнопка только подставляет логин и пароль — нажмите «Войти».'),
        el(
          'div',
          { class: 'row' },
          accounts.map((a) =>
            el(
              'button',
              {
                type: 'button',
                title: a.groups.join(', '),
                onclick: () => {
                  login.value = a.login;
                  password.value = a.password;
                  error.textContent = '';
                },
              },
              a.full_name.replace('Демо ', ''),
            ),
          ),
        ),
      );
    }
  } catch (e) {
    /* без подсказок */
  }
}

async function signedIn(me) {
  state.me = me;
  state.refs = await api('/refs');
  setHeader(true);
  arrangeNav(me);
  $('#who').textContent = $('#who-full').textContent = `${me.full_name} · ${me.role_title}`;
  // первый экран: на телефоне — ввод у стойла, на широком экране — задачи на сегодня
  if (!location.hash)
    location.hash = window.matchMedia('(max-width: 700px)').matches && enters() ? '#/fast' : '#/today';
  else route();
}

function changePassword() {
  dialog(
    'Сменить пароль',
    [
      { name: 'old_password', label: 'Текущий пароль', type: 'password', required: true },
      { name: 'new_password', label: 'Новый пароль, от 8 символов', type: 'password', required: true },
    ],
    (v) => api('/auth/password', { method: 'POST', body: v }),
    { note: 'Другие ваши сессии будут завершены.' },
  );
}

// ---------- маршрутизация ----------

const ROUTES = {
  '': ['dashboard', dashboard],
  today: ['today', () => todayPage()],
  group: ['group', () => groupPage()],
  scan: ['animals', (...a) => scanRoute(...a)],
  qr: ['animals', (...a) => qrPage(...a)],
  document: ['animals', (...a) => documentPage(...a)],
  fast: ['fast', (...a) => fastPage(...a)],
  animals: ['animals', animals],
  animal: ['animals', animal],
  review: ['review', review],
  imports: ['imports', imports],
  journal: ['journal', journal],
  settings: ['settings', settingsPage],
  analytics: ['analytics', (...a) => analyticsPage(...a)],
  report: ['analytics', (...a) => reportPage(...a)],
  users: ['users', usersPage],
};

async function route() {
  if (!state.me) return;
  const ticket = ++state.render;
  const [path, query] = location.hash.replace(/^#\/?/, '').split('?');
  const [name, ...args] = path.split('/');
  markNav(name);
  document.title = 'Цифровой паспорт КРС'; // отчёт меняет название: оно становится именем PDF
  try {
    const [page, render] = ROUTES[name] || ROUTES[''];
    if (!state.me.pages.includes(page)) throw new Error('Этот раздел недоступен вашей роли');
    document.body.dataset.page = page;
    const nodes = await render(args, new URLSearchParams(query));
    if (ticket === state.render)
      $('#main').replaceChildren(...[sectionSwitch(name), nodes].flat(Infinity).filter(Boolean));
  } catch (e) {
    if (ticket === state.render && state.me) $('#main').replaceChildren(el('p', { class: 'error' }, e.message));
  }
}

async function start() {
  $('#logout').addEventListener('click', async () => {
    try {
      await api('/auth/logout', { method: 'POST', body: {} });
    } catch (e) {
      toast(e.message, true);
    }
    location.hash = '';
    showLogin();
  });
  $('#password').addEventListener('click', changePassword);
  $('#search').addEventListener('submit', (e) => {
    e.preventDefault();
    location.hash = '#/animals?' + qs({ q: e.target.q.value });
  });
  setupScanner();
  setupMenus();
  window.addEventListener('hashchange', () => {
    document.querySelectorAll('dialog').forEach((d) => d.close());
    route();
  });
  let me = null;
  try {
    me = await api('/auth/me');
  } catch (e) {
    /* не вошли */
  }
  if (me) await signedIn(me);
  else await showLogin();
}

// запуск после загрузки всех скриптов: маршруты и сканер объявлены в соседних файлах
document.addEventListener('DOMContentLoaded', () =>
  start().catch((e) => {
    $('#main').textContent = e.message;
  }),
);
