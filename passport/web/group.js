'use strict';
// Групповой ввод вакцинаций и исследований: параметры → проверка списка → одно сохранение.
// Использует el, api, state, qs, dialog, table, toast, animalLink, human, newRequestId из соседних файлов.

const GROUP_RESULTS = { NEG: 'Отрицательно', UNKNOWN: 'Пока не известен', POS: 'ПОЛОЖИТЕЛЬНО' };

function groupField(label, control) {
  return el('label', {}, label, control);
}

/** Список животных с галочками; onSave получает выбранных и отмеченные результаты. */
function groupList(data, onSave) {
  const rows = data.items.map((a) => {
    const check = el('input', {
      type: 'checkbox',
      checked: !a.blocked,
      disabled: !!a.blocked,
      'aria-label': `Включить № ${a.inv}`,
    });
    const result =
      data.vaccination || a.blocked
        ? null
        : el(
            'select',
            { 'aria-label': `Результат для № ${a.inv}` },
            el('option', { value: '' }, 'как у всех'),
            Object.entries(GROUP_RESULTS).map(([v, t]) => el('option', { value: v }, t)),
          );
    const node = el(
      'li',
      { class: 'task pick ' + (a.blocked ? 'off' : a.warnings.length ? 'gap' : 'info') },
      el(
        'label',
        { class: 'who' },
        check,
        el(
          'span',
          {},
          el('b', {}, `№ ${a.inv ?? '—'}`),
          ` ${a.name || ''}`,
          el('span', { class: 'muted small block' }, a.inj || 'без ИНЖ'),
        ),
      ),
      el(
        'div',
        { class: 'what' },
        a.last ? `Последний раз: ${human(a.last)}` : 'Раньше не проводилось',
        a.blocked ? el('span', { class: 'block' }, `Нельзя: ${a.blocked}`) : null,
        a.warnings.map((w) => el('span', { class: 'block' }, badge(w, 'gap'))),
      ),
      result,
    );
    return { a, check, result, node };
  });
  const counter = el('strong', { role: 'status' });
  const save = el('button', {
    type: 'button',
    class: 'primary',
    onclick: () =>
      onSave(
        rows.filter((r) => r.check.checked),
        rows,
      ),
  });
  // «Выбрано N из M» считается в браузере: отмеченные флажки из списка GET /api/group/animals (животные,
  // чья текущая группа по movement совпадает с выбранной).
  const update = () => {
    const picked = rows.filter((r) => r.check.checked).length;
    for (const r of rows) {
      r.node.classList.toggle('excluded', !r.check.checked && !r.a.blocked);
      if (r.result) r.result.disabled = !r.check.checked;
    }
    counter.textContent = `Выбрано ${picked} из ${rows.length}`;
    save.textContent = `Проверить и сохранить (${picked})`;
    save.disabled = !picked;
  };
  const all = (value) => {
    for (const r of rows) if (!r.a.blocked && !r.node.hidden) r.check.checked = value;
    update();
  };
  const find = el('input', {
    type: 'search',
    'aria-label': 'Найти в списке',
    placeholder: 'Найти по номеру или кличке',
    oninput: (e) => {
      const q = e.target.value.trim().toLowerCase();
      for (const r of rows)
        r.node.hidden = !!q && !`${r.a.inv} ${r.a.name || ''} ${r.a.inj || ''}`.toLowerCase().includes(q);
    },
  });
  const list = el(
    'ul',
    { class: 'tasks', onchange: update },
    rows.map((r) => r.node),
  );
  update();
  return el(
    'section',
    { class: 'card' },
    el('h2', {}, `${data.group}: ${data.type}, ${human(data.date)}`),
    el(
      'p',
      { class: 'muted small' },
      'Снимите галочки с тех, кого не обрабатывали. Кнопки «все» действуют на видимые в поиске строки.',
    ),
    el(
      'div',
      { class: 'row groupbar' },
      find,
      el('button', { type: 'button', onclick: () => all(true) }, 'Выбрать всех'),
      el('button', { type: 'button', onclick: () => all(false) }, 'Снять всех'),
    ),
    list,
    el('div', { class: 'row groupsave' }, counter, save),
  );
}

/** Окно подтверждения: что именно будет записано. */
function confirmGroup(form, picked, rows, requestId) {
  const numbers = (items) =>
    items
      .slice(0, 40)
      .map((r) => r.a.inv ?? r.a.animal_id)
      .join(', ') + (items.length > 40 ? ` и ещё ${items.length - 40}` : '');
  const marks = Object.fromEntries(picked.filter((r) => r.result?.value).map((r) => [r.a.animal_id, r.result.value]));
  const positive = picked.filter((r) => marks[r.a.animal_id] === 'POS');
  const skipped = rows.filter((r) => !r.check.checked);
  const note = [
    `Группа: ${form.group}`,
    `Мероприятие: ${form.type}`,
    `Дата: ${human(form.date)}`,
    form.product ? `Препарат / метод: ${form.product}` : null,
    form.series ? `Серия: ${form.series}` : null,
    form.result ? `Общий результат: ${GROUP_RESULTS[form.result]}` : null,
    `Будет записано животных: ${picked.length}`,
    skipped.length ? `Не включены (${skipped.length}): ${numbers(skipped)}` : 'Включены все животные группы',
    positive.length ? `⚠ ПОЛОЖИТЕЛЬНЫЙ результат (${positive.length}): ${numbers(positive)}` : null,
    Object.keys(marks).length > positive.length
      ? `Отдельный результат отмечен ещё у ${Object.keys(marks).length - positive.length}`
      : null,
  ]
    .filter(Boolean)
    .join('\n');
  const fields = positive.length
    ? [{ name: 'positive', label: 'Подтверждаю положительные результаты', type: 'checkbox' }]
    : [];
  dialog(
    'Проверьте перед сохранением',
    fields,
    async (v) => {
      if (positive.length && !v.positive) throw new Error('Подтвердите положительные результаты');
      try {
        await api('/group/procedures', {
          method: 'POST',
          body: {
            ...form,
            request_id: requestId,
            results: marks,
            animal_ids: picked.map((r) => r.a.animal_id),
            expected_count: picked.length,
          },
        });
      } catch (e) {
        throw e.offline ? new Error('Нет связи с сервером. Нажмите «Сохранить» ещё раз: повтор не создаст дублей.') : e;
      }
    },
    { note, button: `Сохранить записи: ${picked.length}`, done: `Сохранено записей: ${picked.length}` },
  );
}

function groupForm(options) {
  const area = el('div', { 'aria-live': 'polite' });
  const select = (name, items) =>
    el(
      'select',
      { name, required: true },
      el('option', { value: '' }, '— выберите —'),
      items.map(([v, t]) => el('option', { value: v }, t)),
    );
  const group = select(
    'group',
    options.groups.map((g) => [g.name, `${g.name} — ${g.count} гол.`]),
  );
  const type = select(
    'type',
    options.procedures.map((p) => [p.name, p.name]),
  );
  const date = el('input', { name: 'date', type: 'date', required: true, value: options.today, max: options.today });
  const product = el('input', { name: 'product', type: 'text', maxlength: 200, autocomplete: 'off' });
  const series = el('input', { name: 'series', type: 'text', maxlength: 200, autocomplete: 'off' });
  const result = select('result', [
    ['NEG', GROUP_RESULTS.NEG],
    ['UNKNOWN', GROUP_RESULTS.UNKNOWN],
  ]);
  result.required = false;
  const resultField = groupField('Результат для всех *', result);
  const hint = el('p', { class: 'muted small wide' });
  resultField.hidden = true;
  const error = el('p', { class: 'error wide', role: 'alert' });
  let ticket = 0;
  const reset = () => {
    ticket += 1;
    area.replaceChildren();
    error.textContent = '';
  }; // список относится только к этим параметрам
  const kind = () => options.procedures.find((p) => p.name === type.value);
  type.addEventListener('change', () => {
    const picked = kind();
    product.value = picked?.product || '';
    series.value = picked?.series || '';
    result.value = '';
    resultField.hidden = !picked || picked.vaccination;
    hint.textContent = !picked
      ? ''
      : picked.vaccination
        ? 'Препарат и серия подставлены из последней записи: сверьте с флаконом.'
        : 'Положительный результат отмечается только у конкретного животного в списке.';
  });
  const form = el(
    'form',
    {
      class: 'card fields',
      onchange: reset,
      oninput: reset,
      onsubmit: async (event) => {
        event.preventDefault();
        reset();
        const mine = ticket;
        const picked = kind();
        const values = {
          group: group.value,
          type: type.value,
          date: date.value,
          product: product.value.trim(),
          series: series.value.trim(),
          result: picked?.vaccination ? null : result.value,
        };
        if (picked?.vaccination && !(values.product && values.series)) {
          error.textContent = 'Укажите препарат и серию';
          return;
        }
        if (picked && !picked.vaccination && !values.result) {
          error.textContent = 'Выберите результат для всех';
          return;
        }
        try {
          const data = await api('/group/animals?' + qs({ group: values.group, type: values.type, date: values.date }));
          if (mine !== ticket) return;
          const requestId = newRequestId(); // не меняется при повторной отправке этого списка
          area.replaceChildren(groupList(data, (chosen, rows) => confirmGroup(values, chosen, rows, requestId)));
          area.firstChild.scrollIntoView({ block: 'start' });
        } catch (e) {
          if (mine === ticket) error.textContent = e.message;
        }
      },
    },
    groupField('Группа *', group),
    groupField('Мероприятие *', type),
    groupField('Дата *', date),
    groupField('Препарат / метод', product),
    groupField('Серия', series),
    resultField,
    hint,
    error,
    el('div', { class: 'row wide' }, el('button', { type: 'submit', class: 'primary' }, 'Показать животных')),
  );
  return [form, area];
}

function groupHistory(items) {
  const cancel = (e) =>
    dialog(
      `Отменить операцию № ${e.id}`,
      [{ name: 'reason', label: 'Причина отмены', type: 'area', required: true }],
      (v) => api(`/group/entries/${e.id}/cancel`, { method: 'POST', body: v }),
      {
        note: `Будут отменены записи: ${e.active - e.edited}. ${e.edited ? `Исправленные вручную (${e.edited}) останутся. ` : ''}История и причина сохранятся в журнале.`,
        button: 'Отменить операцию',
        done: 'Операция отменена',
      },
    );
  return [
    el('h2', {}, 'Последние групповые операции'),
    table(
      [
        ['№', (e) => e.id],
        [
          'Что',
          (e) => [
            `${e.type}, ${human(e.date)}`,
            el(
              'div',
              { class: 'small muted' },
              [e.group, e.product, e.series && `серия ${e.series}`].filter(Boolean).join(' · '),
            ),
          ],
        ],
        ['Записей', (e) => (e.active === e.total ? e.total : `${e.active} из ${e.total} действуют`)],
        ['Кто и когда (UTC)', (e) => [e.author, el('div', { class: 'small muted' }, e.created_at)]],
        [
          '',
          (e) =>
            e.can_cancel
              ? el('button', { type: 'button', onclick: () => cancel(e) }, 'Отменить всю')
              : e.active
                ? null
                : badge('отменена'),
        ],
      ],
      items,
      'Групповых операций ещё не было',
    ),
  ];
}

async function groupPage() {
  const entry = can('event.vet_procedure');
  const [options, history] = await Promise.all([entry ? api('/group/options') : null, api('/group/entries')]);
  return [
    el('h1', {}, entry ? 'Групповой ввод' : 'Групповые операции'),
    el(
      'p',
      { class: 'muted small' },
      entry
        ? 'Вакцинации и исследования сразу для группы. Сохраняются все выбранные или никто; у каждого животного остаётся своя запись в паспорте и журнале.'
        : 'Вносит ветврач. Здесь можно проверить операции и при необходимости отменить.',
    ),
    entry ? groupForm(options) : null,
    groupHistory(history.items),
  ];
}
