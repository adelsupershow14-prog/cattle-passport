'use strict';
// Экран «Быстрое внесение». Использует el, api, state, badge, toast, editRecord, cancelRecord из app.js.

const newRequestId = () =>
  window.crypto && crypto.randomUUID
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;

function addDays(date, count) {
  const d = new Date(`${date}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + count);
  return d.toISOString().slice(0, 10);
}

const human = (date) => (date ? date.split('-').reverse().join('.') : '—');

// ---------- элементы формы ----------

function chips(name, legend, options, value) {
  return el(
    'fieldset',
    {},
    el('legend', {}, legend),
    el(
      'div',
      { class: 'chips' },
      options.map((o) => {
        const [v, title] = Array.isArray(o) ? o : [o, o];
        return el(
          'label',
          {},
          el('input', { type: 'radio', name, value: v, checked: String(v) === String(value ?? '') }),
          el('span', {}, title),
        );
      }),
    ),
  );
}

function input(name, label, type = 'text', value = '', attrs = {}) {
  const node =
    type === 'area'
      ? el('textarea', { name, rows: 2, ...attrs }, value)
      : el('input', {
          name,
          type,
          value,
          ...(type === 'number' ? { inputmode: 'decimal', step: 'any' } : {}),
          ...attrs,
        });
  return el('label', { class: 'field' }, el('span', {}, label), node);
}

const check = (name, label, checked) =>
  el('label', { class: 'check' }, el('input', { type: 'checkbox', name, checked }), label);

// значение поля формы: радиокнопки, флажки и обычные поля
function read(form, name) {
  const node = form.elements[name];
  if (!node) return undefined;
  if (node.type === 'checkbox') return node.checked;
  return String(node.value || '').trim();
}

// ---------- формы сценариев: [элементы, сбор данных] ----------

function scenarioForm(kind, card, cfg) {
  const today = cfg.today;
  const date = (label = 'Дата') => input('date', label, 'date', today, { max: today, required: true });
  const take = (form, names) => Object.fromEntries(names.map((n) => [n, read(form, n)]));
  const simple = (nodes, names) => [nodes, (form) => take(form, names)];

  if (kind === 'health') {
    const hint = el('p', { class: 'hold', 'aria-live': 'polite' });
    const nodes = [
      chips('diagnosis', 'Диагноз', cfg.diagnoses),
      chips('udder_quarter', 'Четверть вымени (для мастита, необязательно)', ['п/л', 'п/п', 'з/л', 'з/п']),
      cfg.drugs.length
        ? el(
            'fieldset',
            {},
            el('legend', {}, 'Частые препараты'),
            el(
              'div',
              { class: 'chips' },
              cfg.drugs.map((d) =>
                el(
                  'label',
                  {},
                  el('input', {
                    type: 'radio',
                    name: 'drug_pick',
                    value: d,
                    onchange: (e) => {
                      e.target.form.elements.drug.value = d;
                    },
                  }),
                  el('span', {}, d),
                ),
              ),
            ),
          )
        : null,
      input('drug', 'Препарат', 'text', '', { required: true, autocomplete: 'off' }),
      date('Дата начала лечения'),
      input('course_days', 'Курс, дней', 'number', 1, { min: 1, max: 60, required: true }),
      input('milk_hold_days', 'Ожидание по молоку, дней после лечения (0 — без ограничения)', 'number', '', {
        min: 0,
        max: 120,
        required: true,
      }),
      hint,
      input('note', 'Комментарий', 'area'),
    ];
    const preview = (form) => {
      const start = read(form, 'date');
      const course = Number(read(form, 'course_days')) || 1;
      const raw = read(form, 'milk_hold_days');
      const rule = cfg.milk_hold_rule;
      if (!start || raw === '') hint.textContent = 'Укажите срок ожидания из инструкции к препарату.';
      else if (Number(raw) === 0) hint.textContent = 'Молоко без ограничения.';
      else
        hint.textContent = `Молоко не сдавать по ${human(addDays(start, (rule.from_last_dose ? course - 1 : 0) + Number(raw) + rule.extra_days))} включительно.`;
    };
    return [
      nodes,
      (form) => take(form, ['diagnosis', 'udder_quarter', 'drug', 'date', 'course_days', 'milk_hold_days', 'note']),
      preview,
    ];
  }
  if (kind === 'recovery') {
    const nodes = [
      chips(
        'case_id',
        'Какое лечение закрыть',
        card.cases.map((c) => [
          c.case_id,
          `${c.raw_text} с ${human(c.date)} · ${c.drugs}${c.hold_until ? ` · молоко по ${human(c.hold_until)}` : ''}`,
        ]),
        card.cases.length === 1 ? card.cases[0].case_id : '',
      ),
      date('Дата выздоровления'),
      input('hold_until', 'Конец ожидания по молоку (пусто — оставить расчётный)', 'date', ''),
      check('confirm_shorter', 'Сокращаю ожидание по молоку осознанно'),
      input('note', 'Комментарий', 'area'),
    ];
    return simple(nodes, ['case_id', 'date', 'hold_until', 'confirm_shorter', 'note']);
  }
  if (kind === 'vet_procedure') {
    const result = el('div');
    const nodes = [
      chips(
        'type',
        'Мероприятие',
        cfg.procedures.map((p) => p.name),
      ),
      result,
      date(),
      input('product', 'Препарат / метод'),
      input('series', 'Серия'),
    ];
    let shown = null;
    const preview = (form) => {
      const picked = cfg.procedures.find((p) => p.name === read(form, 'type'));
      if (!picked || picked.name === shown) return;
      shown = picked.name;
      form.elements.product.value = picked.product || '';
      form.elements.series.value = picked.series || '';
      result.replaceChildren(
        picked.vaccination
          ? el('p', { class: 'muted' }, 'Вакцинация: результат не требуется. Проверьте серию.')
          : chips('result', 'Результат', [
              ['NEG', 'Отрицательно'],
              ['POS', 'ПОЛОЖИТЕЛЬНО'],
              ['UNKNOWN', 'Пока не известен'],
            ]),
      );
    };
    return [
      nodes,
      (form) => {
        const picked = cfg.procedures.find((p) => p.name === read(form, 'type'));
        return {
          ...take(form, ['type', 'date', 'product', 'series']),
          result: picked?.vaccination ? 'NA' : read(form, 'result'),
        };
      },
      preview,
    ];
  }
  if (kind === 'insemination') {
    return simple(
      [
        date(),
        chips(
          'bull_id',
          'Бык',
          cfg.bulls.map((b) => [b.id, `${b.name} ${b.code}`]),
        ),
        chips('heat_method', 'Как выявили готовность', ['наблюдение', 'синхронизация']),
        check('sexed', 'Семя с заданным полом'),
        input('technician', 'Техник', 'text', cfg.author),
      ],
      ['date', 'bull_id', 'heat_method', 'sexed', 'technician'],
    );
  }
  if (kind === 'pregnancy_check') {
    const list = card.pending_inseminations;
    return simple(
      [
        chips(
          'insemination_id',
          'Осеменение',
          list.map((i) => [i.id, `${human(i.date)} · ${i.bull}`]),
          list.length === 1 ? list[0].id : '',
        ),
        chips('result', 'Результат УЗИ', [
          ['PREGNANT', 'Стельная'],
          ['OPEN', 'Яловая'],
        ]),
        date('Дата УЗИ'),
      ],
      ['insemination_id', 'result', 'date'],
    );
  }
  if (kind === 'movement') {
    return simple(
      [
        chips(
          'to_group',
          `Куда перевести (сейчас: ${card.group || 'не определена'})`,
          cfg.groups.filter((g) => g !== card.group),
        ),
        date(),
        input('reason', 'Основание (необязательно)'),
      ],
      ['to_group', 'date', 'reason'],
    );
  }
  if (kind === 'milk_test') {
    return simple(
      [
        input('milk_kg', 'Удой за сутки, кг', 'number', '', { required: true }),
        date(),
        input('fat_pct', 'Жир, % (необязательно)', 'number'),
        input('protein_pct', 'Белок, % (необязательно)', 'number'),
        input('scc', 'Соматические клетки, тыс./мл (необязательно)', 'number'),
      ],
      ['milk_kg', 'date', 'fat_pct', 'protein_pct', 'scc'],
    );
  }
  // отёл
  const calf = (i) =>
    el(
      'div',
      {},
      chips(`sex${i}`, `Телёнок ${i}: пол`, [
        ['F', 'Тёлочка'],
        ['M', 'Бычок'],
      ]),
      input(`inv${i}`, `Телёнок ${i}: инв. №`, 'number'),
      input(`weight${i}`, `Телёнок ${i}: вес, кг (необязательно)`, 'number'),
      check(`dead${i}`, `Телёнок ${i} не выжил`),
    );
  const second = el('div');
  const twin = el(
    'button',
    {
      type: 'button',
      class: 'big',
      onclick: () => {
        second.replaceChildren(calf(2));
        twin.remove();
      },
    },
    '+ Двойня: второй телёнок',
  );
  return [
    [
      date(),
      chips('ease', 'Ход отёла', ['лёгкий', 'с помощью', 'тяжёлый']),
      check('retained_placenta', 'Задержание последа'),
      calf(1),
      second,
      twin,
    ],
    (form) => ({
      ...take(form, ['date', 'ease', 'retained_placenta']),
      calves: [1, 2]
        .filter((i) => form.elements[`sex${i}`])
        .map((i) => ({
          sex: read(form, `sex${i}`),
          inv: read(form, `inv${i}`),
          weight_kg: read(form, `weight${i}`),
          alive: !read(form, `dead${i}`),
        })),
    }),
  ];
}

// ---------- экран ----------

function holdNote(hold) {
  if (hold.active)
    return el('div', { class: 'hold', role: 'alert' }, `⚠ Молоко не сдавать по ${human(hold.until)} включительно`);
  if (hold.until)
    return el(
      'div',
      { class: 'hold' },
      `Проверьте: по последним данным журнала ожидание по молоку было до ${human(hold.until)}`,
    );
  return el('p', { class: 'muted' }, 'Действующего ожидания по молоку нет.');
}

function miniCard(c, change) {
  const kind = { risk: 'critical', treatment: 'conflict', clear: 'good' }[c.vet.status];
  return el(
    'div',
    { class: 'card', 'data-card': c.animal_id },
    el('div', { class: 'num' }, `№ ${c.inv}`),
    el('div', {}, el('strong', {}, c.name || 'без клички'), ` · ${c.sex === 'F' ? 'самка' : 'самец'}`),
    el('div', {}, `ИНЖ: ${c.inj || 'нет'}`),
    el('div', {}, `Группа: ${c.group || 'не определена'}${c.lactation_no ? ` · лактация ${c.lactation_no}` : ''}`),
    el(
      'p',
      {},
      badge(c.vet.title, kind),
      c.vet.details.map((d) => el('div', { class: 'small' }, d)),
    ),
    holdNote(c.hold),
    change ? el('button', { type: 'button', class: 'big', onclick: change }, 'Другое животное') : null,
  );
}

function recentList(items, title, manager) {
  return [
    el('h2', {}, title),
    items.length
      ? el(
          'div',
          { class: 'stack' },
          items.map((e) =>
            el(
              'div',
              { class: 'card' },
              el(
                'div',
                { class: 'row' },
                el('a', { href: `#/animal/${e.animal_id}` }, `№ ${e.inv ?? '—'} ${e.name || ''}`),
                badge(e.state, e.state === 'отменена' ? '' : e.state === 'исправлена' ? 'gap' : 'good'),
              ),
              el('div', {}, `${e.title}: ${e.summary}`),
              el('div', { class: 'small muted' }, `${e.author} · ${e.created_at} UTC`),
              manager && e.state !== 'отменена' && can('record.cancel_any')
                ? el(
                    'button',
                    {
                      type: 'button',
                      onclick: () => cancelRecord(e.record.type, e.record.id, `${e.title}, № ${e.inv}`),
                    },
                    'Отменить',
                  )
                : null,
            ),
          ),
        )
      : el('p', { class: 'empty' }, 'Записей пока нет'),
  ];
}

async function fastPage([target, preset] = []) {
  if (target) {
    // пришли по QR-коду или из задач: #/fast/<id>[/<сценарий>]. Адрес сразу упрощаем, чтобы не сбрасывать форму повторно
    state.fast = { animalId: Number(target), scenario: null, saved: null, preset };
    history.replaceState(null, '', '#/fast');
  }
  const cfg = await api('/fast/config');
  const box = el('div', { class: 'fast' });
  state.fast ||= { animalId: null, scenario: null, saved: null };
  const memory = state.fast;
  const show = (...nodes) => box.replaceChildren(...nodes.flat(Infinity).filter(Boolean));

  if (!cfg.scenarios.length) {
    // руководитель: контроль
    const data = await api('/fast/entries?limit=50');
    show(
      el('h1', {}, 'Быстрые записи сотрудников'),
      el(
        'p',
        { class: 'muted' },
        'Ваша роль не вносит события. Здесь можно проверить и при необходимости отменить запись.',
      ),
      recentList(data.items, 'Последние', true),
    );
    return box;
  }

  const restart = () => {
    Object.assign(memory, { animalId: null, scenario: null, saved: null });
    search();
  };

  // голосовой ввод только выбирает животное и сценарий и заполняет форму: сохраняет обычная кнопка формы
  let current = null; // открытая карточка
  const voice = voicePanel({
    context: () => current,
    onResult: async (result) => {
      Object.assign(memory, {
        animalId: result.animal.animal_id,
        scenario: null,
        saved: null,
        preset: null,
        voice: result,
      });
      await work();
    },
  });

  async function search() {
    current = null;
    const results = el('div', { class: 'stack', 'aria-live': 'polite' });
    let ticket = 0;
    let timer = null;
    const find = async (q) => {
      const mine = ++ticket;
      if (!q) {
        results.replaceChildren();
        return;
      }
      try {
        const data = await api('/fast/search?' + qs({ q }));
        if (mine !== ticket) return;
        results.replaceChildren(
          ...data.items.map((a) =>
            el(
              'button',
              {
                type: 'button',
                class: 'big',
                onclick: () => {
                  Object.assign(memory, { animalId: a.animal_id, scenario: null, saved: null });
                  work();
                },
              },
              el('strong', {}, `№ ${a.inv}`),
              ` ${a.name || ''}`,
              el('div', { class: 'small' }, `${a.inj || 'без ИНЖ'} · ${a.current_group || 'без группы'}`),
            ),
          ),
          el(
            'p',
            { class: 'muted' },
            !data.items.length
              ? 'В стаде (на вашем участке) не найдено.'
              : data.more
                ? 'Есть ещё совпадения: наберите больше.'
                : '',
          ),
        );
      } catch (e) {
        if (mine === ticket) results.replaceChildren(el('p', { class: 'error' }, e.message));
      }
    };
    const field = el('input', {
      type: 'search',
      'aria-label': 'Инв. №, ИНЖ или кличка',
      placeholder: 'Инв. №, ИНЖ или кличка',
      autocomplete: 'off',
      enterkeyhint: 'search',
      oninput: (e) => {
        clearTimeout(timer);
        timer = setTimeout(() => find(e.target.value.trim()), 250);
      },
    });
    const mine = await api('/fast/entries?limit=5');
    show(el('h1', {}, 'Быстрое внесение'), voice, field, results, recentList(mine.items, 'Ваши последние записи'));
    field.focus();
  }

  async function work() {
    let card;
    try {
      card = await api(`/fast/animals/${memory.animalId}`);
    } catch (e) {
      toast(e.message, true);
      restart();
      return;
    }
    current = { animal_id: card.animal_id, inv: card.inv };
    if (memory.saved) {
      await confirmation(card);
      return;
    }
    const area = el('div');
    const buttons = el(
      'div',
      { class: 'actions' },
      card.scenarios.map((s) =>
        el(
          'button',
          {
            type: 'button',
            disabled: !s.enabled,
            'data-key': s.key,
            'aria-pressed': 'false',
            onclick: () => open(s.key),
          },
          s.title,
          s.why ? el('small', {}, s.why) : null,
        ),
      ),
    );

    function open(key) {
      memory.scenario = key;
      for (const b of buttons.children) b.setAttribute('aria-pressed', String(b.dataset.key === key));
      const [nodes, collect, preview] = scenarioForm(key, card, cfg);
      const requestId = newRequestId(); // не меняется при повторной отправке этой формы
      const error = el('p', { class: 'error', role: 'alert' });
      const save = el('button', { type: 'submit', class: 'primary save' }, `Сохранить для № ${card.inv}`);
      const form = el(
        'form',
        {
          class: 'card',
          novalidate: true,
          oninput: () => preview?.(form),
          onchange: () => preview?.(form),
          onsubmit: async (event) => {
            event.preventDefault();
            error.textContent = '';
            const data = collect(form);
            if (data.result === 'POS' && !window.confirm(`Положительный результат у № ${card.inv}. Всё верно?`)) return;
            save.disabled = true;
            try {
              const response = await api('/fast/entries', {
                method: 'POST',
                body: { scenario: key, animal_id: card.animal_id, expected_inv: card.inv, request_id: requestId, data },
              });
              memory.saved = response.entry;
              window.scrollTo(0, 0);
              await confirmation(response.card);
            } catch (e) {
              error.textContent = e.offline
                ? 'Нет связи с сервером. Данные в форме сохранены: нажмите «Сохранить» ещё раз.'
                : e.message;
              save.disabled = false;
              error.scrollIntoView({ block: 'center' });
            }
          },
        },
        el('h2', {}, card.scenarios.find((s) => s.key === key).title),
        nodes,
        el('p', { class: 'muted small' }, `Автор: ${cfg.author} · ${state.me.role_title}`),
        error,
        save,
      );
      area.replaceChildren(form);
      preview?.(form);
      form.scrollIntoView({ block: 'start' });
    }

    const spoken = memory.voice;
    memory.voice = null;
    const refused = el('div');
    show(voice, miniCard(card, restart), refused, buttons, area);
    if (spoken?.scenario) {
      const target = card.scenarios.find((s) => s.key === spoken.scenario);
      if (target?.enabled) {
        setTimeout(() => {
          open(target.key);
          showVoiceSummary(area.querySelector('form'), spoken, card.inv);
          area.scrollIntoView({ block: 'start' });
        });
      } else {
        refused.replaceChildren(
          ...[
            `«${spoken.scenario_title}» для этого животного недоступно${target?.why ? `: ${target.why}` : ''}.`,
            ...spoken.warnings,
          ].map((w) => el('p', { class: 'voice-warning', role: 'alert' }, w)),
        );
      }
    }
    const wanted = [...buttons.children].find((b) => b.dataset.key === memory.preset && !b.disabled);
    memory.preset = null;
    if (wanted) setTimeout(() => open(wanted.dataset.key)); // после того как экран вставлен в страницу
  }

  async function confirmation(card) {
    const saved = memory.saved;
    const { type, id } = saved.record;
    let record = null;
    try {
      record = await api(`/records/${type}/${id}`);
    } catch (e) {
      /* отменена */
    }
    show(
      el(
        'div',
        { class: 'card done', role: 'status' },
        el('h1', {}, record ? '✓ Сохранено' : 'Запись отменена'),
        el('p', {}, el('strong', {}, `№ ${card.inv} ${card.name || ''}`), ` · ${saved.title}: ${saved.summary}`),
        el('p', { class: 'muted small' }, `${saved.author} · ${saved.created_at} UTC`),
      ),
      voice, // следующую запись можно сразу надиктовать
      miniCard(card),
      el(
        'div',
        { class: 'stack' },
        el('button', { type: 'button', class: 'big primary', onclick: restart }, 'Внести следующее животное'),
        el(
          'button',
          {
            type: 'button',
            class: 'big',
            onclick: () => {
              location.hash = `#/animal/${card.animal_id}`;
            },
          },
          'Открыть паспорт коровы',
        ),
        record && record.can_edit
          ? el(
              'button',
              { type: 'button', class: 'big', onclick: () => editRecord(type, id) },
              'Исправить последнюю запись',
            )
          : null,
        record && record.can_cancel
          ? el(
              'button',
              { type: 'button', class: 'big', onclick: () => cancelRecord(type, id, `${saved.title}, № ${card.inv}`) },
              'Отменить последнюю запись',
            )
          : null,
        el(
          'button',
          {
            type: 'button',
            class: 'big',
            onclick: () => {
              Object.assign(memory, { saved: null, scenario: null });
              work();
            },
          },
          'Ещё событие этой же корове',
        ),
      ),
    );
  }

  if (memory.animalId) await work();
  else await search();
  return box;
}
