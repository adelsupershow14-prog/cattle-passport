'use strict';
// Выписка из паспорта: формирование, просмотр и печать. Использует el, api, table, dialog из app.js.

const ruDate = (d) => (d ? String(d).slice(0, 10).split('-').reverse().join('.') : '—');

async function documentDialog(animal) {
  let data;
  try {
    data = await api(`/animals/${animal.animal_id}/documents`);
  } catch (e) {
    toast(e.message, true);
    return;
  }
  const previous = data.items
    .slice(0, 5)
    .map((d) => `№ ${d.number} от ${ruDate(d.issued_at)} (${d.purpose}) — адрес #/document/${d.id}`);
  let issued = null;
  dialog(
    `Выписка из паспорта — № ${animal.inv ?? '—'}`,
    [
      { name: 'purpose', label: 'Назначение', type: 'select', options: data.purposes, required: true },
      { name: 'recipient', label: 'Кому выдаётся (необязательно)' },
    ],
    async (v) => {
      issued = await api(`/animals/${animal.animal_id}/documents`, { method: 'POST', body: v });
      setTimeout(() => {
        location.hash = `#/document/${issued.id}`;
      });
    },
    {
      button: 'Сформировать',
      done: 'Выписка сформирована',
      note: previous.length
        ? `Ранее выданные: ${previous.join('; ')}`
        : 'Выписка получит номер и сохранится в системе без возможности изменения.',
    },
  );
}

function docTable(title, columns, items, empty = 'Записей нет') {
  return [el('h3', {}, `${title}${items.length ? ` (${items.length})` : ''}`), table(columns, items, empty)];
}

const pairs = (list) =>
  el(
    'dl',
    {},
    list.filter(Boolean).map(([k, v]) => [el('dt', {}, k), el('dd', {}, v || '—')]),
  );

function parentLine(a) {
  if (!a) return null;
  return [
    `ИНЖ ${a.inj || 'нет'}`,
    a.inv && `инв. № ${a.inv}`,
    a.name,
    a.breed,
    a.birth_date && `род. ${ruDate(a.birth_date)}`,
    a.foreign_no && `номер страны происхождения ${a.foreign_no}`,
  ]
    .filter(Boolean)
    .join(', ');
}

const bullLine = (b) => b && [b.code, b.name, b.breed, b.supplier, b.country].filter(Boolean).join(', ');

async function documentPage([id]) {
  const doc = await api(`/documents/${Number(id)}`);
  const c = doc.content;
  const a = c.animal;
  const o = c.origin;
  const s = c.state;
  const h = c.health;
  const RES = { NEG: 'отрицательно', POS: 'ПОЛОЖИТЕЛЬНО', UNKNOWN: 'не определён' };
  const dam = o.dam;
  const missingParent = o.born_here ? 'нет данных в учёте' : 'нет данных: животное поступило без родословной в учёте';

  const sheet = el(
    'article',
    { class: 'sheet' },
    el('div', { class: 'muted' }, c.farm),
    el('h1', {}, 'Выписка из цифрового паспорта животного'),
    el(
      'div',
      {},
      `№ ${doc.number} от ${ruDate(doc.issued_at)} · назначение: ${doc.purpose}${doc.recipient ? ` · для: ${doc.recipient}` : ''}`,
    ),
    el(
      'div',
      { class: 'muted' },
      `Данные в учёте: контрольные дойки по ${ruDate(c.data_as_of.milk_test)}, ветжурнал по ${ruDate(c.data_as_of.health_case)}, исследования и вакцинации по ${ruDate(c.data_as_of.vet_procedure)}. Записи, внесённые в системе позже, тоже включены.`,
    ),

    // самое важное для проверяющего и покупателя — в начале
    h.positive.length
      ? el(
          'div',
          { class: 'alertbox' },
          'Есть положительные результаты исследований: ',
          h.positive.map((x) => `${x.type} ${ruDate(x.date)}`).join('; '),
          h.waived.length ? el('div', {}, `Отметка ветврача о снятии: ${h.waived.join('; ')}`) : null,
        )
      : el('div', { class: 'note' }, 'Положительных результатов исследований в учёте нет.'),
    h.hold_until
      ? el(
          'div',
          { class: 'alertbox' },
          `На ${ruDate(c.prepared_on)} действует ожидание по молоку: по ${ruDate(h.hold_until)} включительно.`,
        )
      : el(
          'div',
          { class: 'note' },
          `Действующего ожидания по молоку на ${ruDate(c.prepared_on)} в учёте нет.`,
          h.journal_hold_until
            ? ` По последним данным журнала открыт срок до ${ruDate(h.journal_hold_until)}: отметка о выздоровлении не внесена.`
            : '',
        ),

    el('h2', {}, '1. Идентификация'),
    pairs([
      ['ИНЖ', a.inj],
      ['Инвентарный №', a.inv],
      ['Кличка', a.name],
      ['Пол', a.sex === 'F' ? 'самка' : 'самец'],
      ['Дата рождения', ruDate(a.birth_date)],
      ['Порода', a.breed],
      a.foreign_no && ['Номер страны происхождения', a.foreign_no],
      [
        'История номеров',
        a.identifiers.map((i) =>
          el(
            'div',
            {},
            `${{ INJ: 'ИНЖ', INV: 'инв. №', FOREIGN: 'иностранный №' }[i.kind]} ${i.value}: с ${ruDate(i.valid_from)}${i.valid_to ? ` по ${ruDate(i.valid_to)}` : ''}`,
          ),
        ),
      ],
    ]),

    el('h2', {}, '2. Происхождение'),
    pairs([
      ['Происхождение', o.origin],
      o.arrival_date && ['Дата поступления', ruDate(o.arrival_date)],
      ['Мать', parentLine(dam) || missingParent],
      ['Отец (бык)', bullLine(o.sire) || missingParent],
      dam && ['Бабка по матери', parentLine(dam.dam) || 'нет данных'],
      dam && ['Дед по матери', dam.sire_code ? `${dam.sire_code} ${dam.sire_name}` : 'нет данных'],
    ]),

    el('h2', {}, '3. Текущее состояние'),
    pairs([
      ['Статус', s.status === 'в стаде' ? 'в стаде' : `выбыло ${ruDate(s.disposal_date)}: ${s.disposal_type}`],
      s.group && ['Группа', s.group],
      s.lactation_no && ['Лактация', `${s.lactation_no}, отёл ${ruDate(s.last_calving)}`],
      s.reproduction && ['Воспроизводство', s.reproduction],
    ]),

    el('h2', {}, '4. Здоровье'),
    docTable(
      'Вакцинации',
      [
        ['Дата', (r) => ruDate(r.date)],
        ['Вакцинация', (r) => r.type],
        ['Препарат', (r) => r.product],
        ['Серия', (r) => r.series],
      ],
      h.vaccinations,
    ),
    docTable(
      'Исследования',
      [
        ['Дата', (r) => ruDate(r.date)],
        ['Исследование', (r) => r.type],
        ['Метод', (r) => r.product],
        ['Серия', (r) => r.series],
        ['Результат', (r) => (r.result === 'POS' ? el('strong', {}, RES.POS) : RES[r.result])],
      ],
      h.examinations,
    ),
    docTable(
      'Болезни и лечение',
      [
        ['Начало', (r) => ruDate(r.date)],
        ['Диагноз', (r) => r.diagnosis],
        ['Препарат, доза', (r) => [r.drug, r.dose_text, r.route].filter(Boolean).join(', ')],
        ['Курс, дн.', (r) => r.course_days],
        ['Молоко не сдавать по', (r) => ruDate(r.milk_hold_until)],
        ['Выздоровление', (r) => (r.recovered_on ? ruDate(r.recovered_on) : 'не отмечено')],
        ['Ветврач', (r) => r.vet],
      ],
      h.treatments,
    ),

    el('h2', {}, '5. Воспроизводство и продуктивность'),
    a.sex === 'F'
      ? [
          docTable(
            // По каждой записи calving: замеров = count(milk_test), средний и максимальный удой, средние жир, белок и
            // соматические клетки — avg по замерам этой лактации (passport/service/document.py).
            'Лактации по контрольным дойкам',
            [
              ['№', (r) => r.lactation_no],
              ['Отёл', (r) => ruDate(r.start_date)],
              ['Замеров', (r) => r.tests],
              ['Средний удой, кг', (r) => r.avg_milk],
              ['Макс., кг', (r) => r.max_milk],
              ['Жир, %', (r) => r.avg_fat],
              ['Белок, %', (r) => r.avg_protein],
              ['Сомат. клетки, тыс./мл', (r) => r.avg_scc],
            ],
            c.lactations,
          ),
          docTable(
            'Отёлы',
            [
              ['Дата', (r) => ruDate(r.date)],
              ['Лактация', (r) => r.lactation_no],
              ['Ход', (r) => r.ease],
              [
                'Телята',
                (r) =>
                  r.calves.map((x) =>
                    el(
                      'div',
                      {},
                      [
                        x.inv ? `№ ${x.inv}` : 'без номера',
                        x.inj,
                        x.sex === 'F' ? 'тёлочка' : 'бычок',
                        x.weight_kg && `${x.weight_kg} кг`,
                        x.alive ? null : 'не выжил',
                      ]
                        .filter(Boolean)
                        .join(', '),
                    ),
                  ),
              ],
              ['Примечание', (r) => r.note],
            ],
            c.calvings,
          ),
          docTable(
            'Осеменения',
            [
              ['Дата', (r) => ruDate(r.date)],
              ['Бык', (r) => `${r.bull_code} ${r.bull_name}`],
              ['УЗИ', (r) => ruDate(r.check_date)],
              ['Результат', (r) => ({ PREGNANT: 'стельная', OPEN: 'яловая' })[r.result]],
            ],
            c.inseminations,
          ),
        ]
      : el('p', {}, 'Для самцов не ведётся.'),

    el('h2', {}, '6. Перемещения и выбытие'),
    docTable(
      'Перемещения между группами',
      [
        ['Дата', (r) => ruDate(r.date)],
        ['Откуда', (r) => r.from_group],
        ['Куда', (r) => r.to_group],
        ['Основание', (r) => r.reason],
      ],
      c.movements,
    ),
    docTable(
      'Выбытие',
      [
        ['Дата', (r) => ruDate(r.date)],
        ['Вид', (r) => r.type],
        ['Причина', (r) => r.reason],
        ['Живой вес, кг', (r) => r.live_weight_kg],
        ['Акт №', (r) => r.act_no],
      ],
      c.disposal,
      'Не выбывало',
    ),

    el('h2', {}, '7. Полнота и достоверность данных'),
    a.restored ? el('p', {}, 'Карточки не было в реестре: она восстановлена по журналам отёлов и выбытия.') : null,
    c.unlinked_vet_rows
      ? el(
          'div',
          { class: 'note' },
          `Записей ветжурнала только с кличкой «${a.name}», не привязанных ни к одному животному: ${c.unlinked_vet_rows}. Часть из них может относиться к этому животному.`,
        )
      : null,
    table(
      [
        ['Замечание', (r) => r.title],
        ['Случаев', (r) => r.count],
        ['Пример', (r) => r.example],
        ['Состояние', (r) => (r.status === 'waived' ? `снято: ${r.resolution}` : 'открыто')],
      ],
      c.remarks,
      'Открытых замечаний к данным нет.',
    ),

    el(
      'div',
      { class: 'signs' },
      el('div', {}, 'Ветеринарный врач: подпись, ФИО, дата'),
      el('div', {}, 'Руководитель хозяйства: подпись, ФИО, дата, печать'),
    ),
    el(
      'p',
      { class: 'foot' },
      `Сформировал: ${doc.issued_by} (${doc.issued_role}), ${doc.issued_at} UTC. Контрольная сумма SHA-256: ${doc.checksum}. `,
      'Это выписка из внутреннего учёта хозяйства на момент формирования. Она не заменяет ветеринарный паспорт и ветеринарные сопроводительные документы установленной формы.',
    ),
  );

  return [
    el(
      'div',
      { class: 'toolbar row' },
      el('button', { class: 'primary', onclick: () => window.print() }, 'Печать / сохранить в PDF'),
      el('a', { href: `#/animal/${doc.animal_id}` }, '← к паспорту'),
      badge(
        doc.intact ? 'Контрольная сумма совпадает' : 'ВНИМАНИЕ: выписка повреждена',
        doc.intact ? 'good' : 'critical',
      ),
    ),
    sheet,
  ];
}
