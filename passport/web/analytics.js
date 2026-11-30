'use strict';
// Раздел «Аналитика»: вкладки, оповещения, графики, таблицы и анализатор факторов.
// Что показывать, решает сервер по роли: здесь рисуется только присланное.

/*
 * ОТКУДА БЕРУТСЯ ЦИФРЫ АНАЛИТИКИ
 *
 * Браузер ничего не суммирует: плитки, графики и таблицы приходят готовыми из passport/analytics/.
 * Общие правила расчёта:
 *   - «дата данных» — настройка as_of_date, иначе последняя дата в milk_test, movement, disposal, calving и
 *     health_case, не позже сегодняшней; период — целые месяцы до этой даты;
 *   - контрольная дойка — дата, на которую в milk_test не меньше milk_session_min_tests замеров;
 *   - группа в расчётах по прошлому — та, в которой животное было в тот день (по movement);
 *   - «в стаде» — нет действующей записи в disposal; спорные копии карточек не считаются.
 *
 * ПРОИЗВОДИТЕЛЬНОСТЬ И НАДОИ, МОЙ УЧАСТОК: ДОЙКА (tabs.py, productivity и milking)
 *   Средний удой, л          avg(milk_test.milk_kg) по коровам с замером в последнюю контрольную дойку;
 *                            значения вне границ milk_min_kg и milk_max_kg отброшены. Подпись — разность с
 *                            предыдущей дойкой.
 *   Суточный удой, л         sum(milk_kg) той же дойки.
 *   Коров с замером          число таких замеров с удоем.
 *   СК выше 200 дважды       коровы в стаде, у которых scc в двух последних замерах milk_test выше 200 тыс./мл.
 *   Графики                  те же avg и sum по каждой дойке; жир и белок — avg(fat_pct), avg(protein_pct);
 *                            доля СК = замеры с scc > 200 / все замеры с scc × 100 %.
 *   Коров в ваших группах    животные в стаде, чья текущая группа — из участка оператора.
 *   С ограничениями          животные с ожиданием по молоку (treatment) или флагом VT-01 (dq_issue).
 *
 * КОЛИЧЕСТВО И ДВИЖЕНИЕ СКОТА (tabs.py, herd)
 *   Поголовье сейчас         животные v_passport в стаде.
 *   В дойных группах         из них в группах «Раздой», «Дойное 1», «Дойное 2», «Новотельные».
 *   Выбыло за период         строки disposal с датой в периоде; «из них падёж» — type = 'гибель'.
 *   Поголовье на конец месяца  кто родился (animal.birth_date) и поступил (arrival_date) не позже даты и ещё не
 *                            выбыл; группа — по movement на эту дату.
 *   Поступление и выбытие    по месяцам: живые телята (calving_calf.alive), поступившие (animal.arrival_date),
 *                            выбывшие (disposal). Отёлы — calving; переводы — movement, кроме kind = 'entry'.
 *
 * ЗДОРОВЬЕ И РИСКИ (tabs.py, health; только роли с ветданными)
 *   Случаев заболеваний      строки health_case за период; «мастит» — диагноз ref_item «Мастит».
 *   С повторным маститом     коровы в стаде с 2 и более случаями за 12 месяцев; записи ближе 14 дней — один случай.
 *   Коро-дней ожидания       дни от health_case.date до treatment.milk_hold_until внутри периода; пересечения у
 *                            одной коровы считаются один раз.
 *   Положительных            vet_procedure с result = 'POS' за период.
 *   Падёж и вет. выбытие     disposal за период: гибель или причина, не относящаяся к зоотехнической.
 *   Удой до и после          ближайшие замеры milk_test не дальше 45 дней до и после записи о болезни.
 *
 * МОЙ УЧАСТОК: РОДИЛЬНОЕ (tabs.py, maternity)
 *   Головы по группам        животные в стаде по текущей группе.
 *   Отёлов за период         calving, где корова была в группе участка в день отёла или накануне.
 *   Телят живых / мёртвых    calving_calf этих отёлов по полю alive; средний вес — avg(weight_kg) живых.
 *   Выбыло с участка         disposal, где группа на дату выбытия — из участка.
 *
 * ЭКОНОМИКА (tabs.py, economy и money.py; только руководитель). Оценка, а не бухгалтерия.
 *   Оценка надоя, л          по каждой дойке sum(milk_kg) × дни с предыдущей дойки (не больше 45, первая — 30).
 *   Недополучено, л          дни ожидания в лактацию × средний удой этой коровы за период (нет замеров — стада).
 *   Падёж и выбраковка       disposal с type «гибель» или «вынужденная выбраковка».
 *   Выручка, ₸               литры × цена литра.
 *   Потери, ₸                недополученные литры × цена + выбывшие головы × оценка потери животного.
 *   Выручка минус себестоимость  литры × (цена − себестоимость).
 */
const PERIOD_TITLES = [
  ['3', '3 месяца'],
  ['6', '6 месяцев'],
  ['12', '12 месяцев'],
  ['24', '2 года'],
  ['0', 'Всё время'],
];
const ALERTS_SHOWN = 4;

const cellNode = (value) => {
  if (value && value.animal_id) return el('a', { href: `#/animal/${value.animal_id}` }, value.text);
  return typeof value === 'number' ? value.toLocaleString('ru-RU') : value;
};
const animalList = (animals, total) =>
  animals.length
    ? el(
        'p',
        { class: 'small animals' },
        animals.map((a) => cellNode(a)).flatMap((n, i) => (i ? [', ', n] : [n])),
        total > animals.length ? ` и ещё ${total - animals.length}` : null,
      )
    : null;

function analyticsHref(tab, params) {
  const query = qs(params);
  return `#/analytics/${tab}${query ? `?${query}` : ''}`;
}

function showBlock(id) {
  const target = $(`#block-${id}`);
  if (!target) return;
  target.scrollIntoView({ block: 'start' });
  target.focus({ preventScroll: true });
}

// Оповещения считает analytics/alerts.py, пороги — настройки (setting), 0 выключает:
//   падение удоя   — две последние контрольные дойки, по всей выборке и по группам от 10 замеров;
//   соматика       — доля коров с scc > 200 в последней дойке с лабораторией выше an_scc_share_pct;
//   всплеск выбытия — за 30 дней не меньше an_disposal_min голов по причине и в an_disposal_ratio раз больше
//                    среднего за шесть предыдущих таких отрезков;
//   положительные  — есть открытые флаги VT-01;
//   деньги         — расчётные потери за 30 дней выше fin_loss_limit или выручка ниже fin_income_min.
function alertCards(alerts, current, params) {
  if (!alerts.length) return el('p', { class: 'card small all-clear' }, 'Пороги оповещений не превышены.');
  const card = (a) =>
    el(
      'div',
      { class: `card alert-card ${a.level}`, role: 'alert' },
      el(
        'p',
        {},
        badge(a.level === 'critical' ? '! Важно' : '! Внимание', a.level === 'critical' ? 'critical' : 'gap'),
        ' ',
        el('strong', {}, a.title),
      ),
      el('p', { class: 'small' }, a.fact),
      el('p', { class: 'small muted' }, [a.threshold, a.group && `группа: ${a.group}`].filter(Boolean).join(' · ')),
      animalList(a.animals, a.total),
      el(
        'a',
        {
          href: analyticsHref(a.tab, { ...params, show: a.section }),
          onclick: () => {
            if (a.tab === current) setTimeout(() => showBlock(a.section));
          },
        },
        'Открыть подробности →',
      ),
    );
  const rest = alerts.slice(ALERTS_SHOWN);
  const list = el('div', { class: 'alerts' }, alerts.slice(0, ALERTS_SHOWN).map(card));
  const more = rest.length
    ? el(
        'button',
        {
          type: 'button',
          onclick: () => {
            list.append(...rest.map(card));
            more.remove();
          },
        },
        `Ещё оповещений: ${rest.length}`,
      )
    : null;
  return [list, more];
}

// Вклад фактора, л (analytics/factors.py). Средний удой двух доек по milk_test; каждая корова — в одной строке:
//   была в обеих дойках — (новый удой − старый) / число коров второй дойки;
//   только во второй    — (её удой − старое среднее) / то же число;
//   только в первой     — −(её удой − старое среднее) / то же число.
// Сумма строк равна изменению среднего удоя. Признаки берутся из movement, calving, disposal, milk_test, а для
// ветврача и руководителя — из health_case и treatment.
function factorsCard(block) {
  const rows = (items) => {
    const max = Math.max(0.01, ...items.map((i) => Math.abs(i.litres || 0)));
    return el(
      'ul',
      { class: 'factors' },
      items.map((i) =>
        el(
          'li',
          {},
          el('div', { class: 'name' }, el('strong', {}, i.factor), el('span', { class: 'muted small' }, i.text)),
          i.litres === null
            ? null
            : el(
                'div',
                { class: `effect ${i.litres < 0 ? 'down' : 'up'}` },
                el('span', { class: 'track' }, el('i', { style: `width:${(50 * Math.abs(i.litres)) / max}%` })),
                el('b', {}, `${i.litres > 0 ? '+' : ''}${chartNumber(i.litres + 0)} л`),
              ),
          i.animals.length
            ? el(
                'details',
                {},
                el('summary', { class: 'small' }, 'Номера животных'),
                animalList(i.animals, typeof i.count === 'number' && i.litres !== null ? i.count : i.animals.length),
              )
            : null,
        ),
      ),
    );
  };
  const one = (b) => [
    el('h3', {}, b.title),
    b.items.length ? rows(b.items) : el('p', { class: 'empty' }, 'Заметных различий нет'),
    b.facts.map((f) => el('p', { class: 'small muted' }, f)),
  ];
  const [first, ...other] = block.blocks;
  return el(
    'section',
    { class: 'card factors-card', id: `block-${block.id}`, tabindex: '-1' },
    el('h2', {}, block.title),
    el('p', { class: 'hint small' }, block.disclaimer),
    block.note ? el('p', { class: 'muted small' }, block.note) : null,
    first
      ? [
          one(first),
          other.length
            ? el(
                'details',
                { class: 'how' },
                el('summary', {}, `Другие заметные изменения: ${other.length}`),
                other.map(one),
              )
            : null,
        ]
      : el('p', { class: 'empty' }, block.empty),
  );
}

function moneyCard(block, params) {
  const fields = [
    ['price', 'Цена литра, ₸'],
    ['cost', 'Себестоимость литра, ₸'],
    ['head', 'Потеря одного животного, ₸'],
  ];
  const inputs = Object.fromEntries(
    fields.map(([key]) => [
      key,
      el('input', {
        type: 'number',
        min: '0',
        step: 'any',
        inputmode: 'decimal',
        name: key,
        value: block.values[key] || '',
      }),
    ]),
  );
  const typed = () => Object.fromEntries(fields.map(([key]) => [key, inputs[key].value]));
  const keys = { price: 'fin_milk_price', cost: 'fin_milk_cost', head: 'fin_head_loss' };
  const store = () =>
    dialog(
      'Сохранить цены для всех расчётов',
      [{ name: 'reason', label: 'Основание (откуда цены)', type: 'area', required: true }],
      async (v) => {
        for (const [key] of fields) {
          const value = Number(inputs[key].value || 0);
          if (value !== block.saved[key])
            await api(`/settings/${keys[key]}`, { method: 'PUT', body: { value, confirmed: false, reason: v.reason } });
        }
        location.hash = analyticsHref('economy', { months: params.months });
      },
      { note: 'Цены видит только руководитель. Изменение попадёт в журнал.' },
    );
  return el(
    'section',
    { class: 'card', id: `block-${block.id}`, tabindex: '-1' },
    el('h2', {}, block.title),
    el(
      'form',
      {
        class: 'row money',
        onsubmit: (e) => {
          e.preventDefault();
          const next = analyticsHref('economy', { ...params, ...typed(), show: '' });
          if (location.hash === next) route();
          else location.hash = next;
        },
      },
      fields.map(([key, label]) => el('label', {}, label, inputs[key])),
      el('button', { type: 'submit', class: 'primary' }, 'Рассчитать'),
      can('settings.manager') ? el('button', { type: 'button', onclick: store }, 'Сохранить в настройки') : null,
    ),
    el(
      'p',
      { class: 'muted small' },
      'Пороги оповещений о потерях и выручке задаются в ',
      el('a', { href: '#/settings' }, 'настройках'),
      '.',
    ),
  );
}

function analyticsBlock(block, params) {
  if (block.kind === 'chart') return chartCard(block);
  if (block.kind === 'factors') return factorsCard(block);
  if (block.kind === 'money') return moneyCard(block, params);
  return el(
    'section',
    { class: 'card table-card', id: `block-${block.id}`, tabindex: '-1' },
    el('h2', {}, `${block.title}${block.total ? `: ${block.total}` : ''}`),
    block.note ? el('p', { class: 'muted small' }, block.note) : null,
    table(
      block.columns.map((c, i) => [c, (r) => cellNode(r[i])]),
      block.rows,
      block.empty,
    ),
  );
}

/** Прежний подробный отчёт по маститу: потери по каждой корове. */
function mastitisReport(result) {
  return el(
    'details',
    { class: 'card how' },
    el('summary', {}, `Подробный отчёт: ${result.title}`),
    result.notes.map((n) => el('p', { class: 'small' }, n)),
    result.how?.length
      ? el(
          'details',
          { class: 'how' },
          el('summary', {}, 'Как считается'),
          result.how.map((n) => el('p', { class: 'small' }, n)),
        )
      : null,
    result.money ? moneyCalculator(result.money) : null,
    table(
      result.columns.map((c, i) => [c, (r) => cellNode(r[i])]),
      result.rows,
    ),
  );
}

/** Скачивание идёт обычным запросом приложения: отказ сервера показывается сообщением, а не файлом с ошибкой. */
async function downloadCsv(tab, params, button) {
  button.disabled = true;
  try {
    const file = await api(`/analytics/${tab}/export.csv?${qs(params)}`);
    const link = el('a', {
      href: URL.createObjectURL(file),
      download: `analytics-${tab}-${new Date().toLocaleDateString('sv-SE')}.csv`,
    });
    document.body.append(link);
    link.click();
    setTimeout(() => {
      URL.revokeObjectURL(link.href);
      link.remove();
    }, 1000);
    toast('CSV-файл сформирован');
  } catch (e) {
    toast(e.message, true);
  }
  button.disabled = false;
}

/** Кнопки выгружают тот же срез, что на экране: параметры берутся из адреса текущего расчёта. */
function exportButtons(tab, params) {
  return el(
    'div',
    { class: 'toolbar row export' },
    el('button', { type: 'button', onclick: (e) => downloadCsv(tab, params, e.currentTarget) }, 'Скачать CSV'),
    el(
      'button',
      {
        type: 'button',
        class: 'primary',
        onclick: () => {
          const q = qs(params);
          location.hash = `#/report/${tab}${q ? `?${q}` : ''}`;
        },
      },
      'Отчёт / PDF',
    ),
    el('span', { class: 'muted small' }, 'С выбранными периодом, группой и рассчитанными ценами.'),
  );
}

/** Печатный отчёт по вкладке: всё содержимое присылает сервер, проверив права роли. */
async function reportPage([tab], query = new URLSearchParams()) {
  const params = Object.fromEntries(['months', 'group', 'price', 'cost', 'head'].map((k) => [k, query.get(k) || '']));
  const r = await api(`/analytics/${encodeURIComponent(tab || '')}/report?${qs(params)}`);
  document.title = r.filename;
  const grid = (columns, rows, empty) =>
    table(
      columns.map((c, i) => [c, (row) => cellNode(row[i])]),
      rows,
      empty,
    );
  const section = (title, ...content) => el('section', {}, el('h2', {}, title), content);
  const part = (b) => {
    if (b.kind === 'table') {
      return section(
        b.total > b.rows.length
          ? `${b.title} (показано ${b.rows.length} из ${b.total}, полный список — в CSV)`
          : b.title,
        b.note ? el('p', { class: 'small' }, b.note) : null,
        grid(b.columns, b.rows, b.empty),
      );
    }
    return section(
      b.title,
      el('p', { class: 'hint small' }, b.disclaimer),
      b.note ? el('p', { class: 'small' }, b.note) : null,
      b.blocks.length
        ? b.blocks.map((f) =>
            el(
              'div',
              {},
              el('h3', {}, f.title),
              grid(f.columns, f.rows, 'Заметных различий нет'),
              f.facts.map((x) => el('p', { class: 'small' }, x)),
            ),
          )
        : el('p', { class: 'empty' }, b.empty),
    );
  };
  const sheet = el(
    'article',
    { class: 'sheet report' },
    el('div', { class: 'farm' }, r.farm),
    el('h1', {}, `${r.project}: отчёт «${r.title}»`),
    el(
      'dl',
      {},
      r.meta.map(([k, v]) => [el('dt', {}, k), el('dd', {}, v)]),
    ),
    r.parameters.length ? section('Параметры расчёта', grid(['Параметр', 'Значение', 'Источник'], r.parameters)) : null,
    r.thresholds.length ? section('Пороги оповещений', grid(['Порог', 'Значение', 'Состояние'], r.thresholds)) : null,
    section(
      'Ключевые показатели',
      el(
        'div',
        { class: 'figures' },
        r.stats.map(([title, value, hint]) =>
          el(
            'div',
            {},
            el('span', {}, title),
            el('b', {}, value === null ? '—' : value.toLocaleString('ru-RU')),
            hint ? el('span', {}, hint) : null,
          ),
        ),
      ),
    ),
    section(
      'Оповещения',
      r.alerts.length
        ? r.alerts.map((a) =>
            el(
              'div',
              { class: a.level === 'Внимание' ? 'alertbox warn' : 'alertbox' },
              el('strong', {}, `${a.level}: ${a.title}`),
              el('div', {}, a.fact),
              el('div', { class: 'small' }, [a.threshold, a.group && `группа: ${a.group}`].filter(Boolean).join(' · ')),
              a.animals
                ? el(
                    'div',
                    { class: 'small' },
                    `Животные: ${a.animals}${a.total > a.animals.split(', ').length ? ` (всего ${a.total})` : ''}`,
                  )
                : null,
            ),
          )
        : el('p', {}, 'Пороги оповещений не превышены.'),
    ),
    r.sections.map(part),
    r.notes.map((n) => el('p', { class: 'small' }, n)),
    el(
      'p',
      { class: 'foot' },
      `${r.disclaimer} Отчёт сформирован из внутреннего учёта хозяйства и не является бухгалтерским или ветеринарным документом.`,
    ),
  );
  return [
    el(
      'div',
      { class: 'toolbar row' },
      el('button', { type: 'button', class: 'primary', onclick: () => window.print() }, 'Печать / сохранить в PDF'),
      el('button', { type: 'button', onclick: (e) => downloadCsv(r.tab, params, e.currentTarget) }, 'Скачать CSV'),
      el('a', { href: analyticsHref(r.tab, params) }, '← к аналитике'),
    ),
    sheet,
  ];
}

async function analyticsPage([id], query = new URLSearchParams()) {
  const overview = await api('/analytics');
  if (!overview.tabs.length) {
    return [
      el('h1', {}, 'Аналитика'),
      el(
        'p',
        { class: 'card' },
        'Вам не назначены дойные или родильные группы — аналитика участка появится после назначения.',
      ),
    ];
  }
  const current = overview.tabs.find((t) => t.id === id) || (id ? null : overview.tabs[0]);
  if (!current) throw new Error('Эта вкладка аналитики недоступна вашей роли');
  const params = Object.fromEntries(['months', 'group', 'price', 'cost', 'head'].map((k) => [k, query.get(k) || '']));
  const data = await api(`/analytics/${current.id}?${qs(params)}`);
  const report = current.id === 'health' && can('analytics.report') ? await api('/analytics/mastitis') : null;
  const go = (change) => {
    location.hash = analyticsHref(current.id, { ...params, ...change });
  };
  const pick = (label, value, options, key) =>
    el(
      'label',
      {},
      label,
      el(
        'select',
        { onchange: (e) => go({ [key]: e.target.value }) },
        options.map(([v, title]) => el('option', { value: v, selected: v === value }, title)),
      ),
    );
  const section = query.get('show');
  if (section) setTimeout(() => showBlock(section));
  // без фильтра по группе — оповещения всех вкладок роли, с фильтром — только по выбранной группе
  const alerts = data.group
    ? data.alerts
    : [...overview.alerts, ...data.alerts.filter((a) => !overview.alerts.some((o) => o.key === a.key))];
  return [
    el('h1', {}, 'Аналитика'),
    el('p', { class: 'muted small' }, `${overview.profile} · данные по ${human(overview.as_of)}`),
    alertCards(alerts, current.id, { months: params.months }),
    overview.tabs.length > 1
      ? el(
          'nav',
          { class: 'switch tabs', 'aria-label': 'Вкладки аналитики' },
          overview.tabs.map((t) =>
            el(
              'a',
              {
                href: analyticsHref(t.id, { months: params.months }),
                class: t.id === current.id ? 'active' : null,
                'aria-current': t.id === current.id ? 'page' : null,
              },
              t.title,
            ),
          ),
        )
      : el('h2', {}, current.title),
    el(
      'div',
      { class: 'row filters' },
      pick('Период', String(data.months), PERIOD_TITLES, 'months'),
      data.groups.length > 1
        ? pick(
            'Группа',
            data.group,
            [
              ['', state.me.role === 'operator' ? 'Все мои группы' : 'Весь комплекс'],
              ...data.groups.map((g) => [g, g]),
            ],
            'group',
          )
        : null,
      el('span', { class: 'muted small' }, data.period),
    ),
    exportButtons(current.id, params),
    data.notes.map((n) => el('p', { class: 'small' }, n)),
    el(
      'div',
      { class: 'grid stats' },
      data.stats.map((s) =>
        el(
          'div',
          { class: 'card tile' },
          el('span', { class: 'muted' }, s.title),
          el('b', {}, s.value === null ? '—' : s.value.toLocaleString('ru-RU')),
          s.hint ? el('span', { class: 'muted small' }, s.hint) : null,
        ),
      ),
    ),
    el(
      'div',
      { class: 'blocks' },
      data.sections.map((b) => analyticsBlock(b, params)),
    ),
    report ? mastitisReport(report) : null,
  ];
}
