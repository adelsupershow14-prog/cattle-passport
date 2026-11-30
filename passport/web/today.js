'use strict';
// Экран «Задачи на сегодня». Использует el, api, state, badge, animalLink, human из соседних файлов.
// Что показывать и какие действия предлагать, решает сервер по роли.

const TASKS_SHOWN = 8;

function taskRow(item, action) {
  return el('li', { class: 'task ' + item.state },
    el('div', { class: 'who' }, animalLink(item), el('span', { class: 'muted small' }, item.group || 'без группы')),
    el('div', { class: 'what' }, item.detail),
    action ? el('button', { type: 'button', 'aria-label': `${action.label}: № ${item.inv}`,
      onclick: () => { location.hash = `#/fast/${item.animal_id}/${action.scenario}`; } }, action.label) : null);
}

function taskBlock(block) {
  const list = el('ul', { class: 'tasks' }, block.items.slice(0, TASKS_SHOWN).map((i) => taskRow(i, block.action)));
  const rest = block.items.slice(TASKS_SHOWN);
  const more = rest.length ? el('button', { type: 'button', onclick: () => {
    list.append(...rest.map((i) => taskRow(i, block.action)));
    more.remove();
  } }, `Показать ещё ${rest.length}`) : null;
  const urgent = block.items.some((i) => i.state === 'critical');
  return el('section', { class: 'card' + (urgent ? ' alert' : ''), id: `task-${block.key}`, tabindex: '-1' },
    el('h2', {}, `${block.title}: ${block.total}`),
    block.note ? el('p', { class: 'muted small' }, block.note) : null,
    block.total ? [list, more] : el('p', { class: 'empty' }, 'Задач нет'),
    block.total > block.items.length ? el('p', { class: 'muted small' }, `Показаны первые ${block.items.length}.`) : null);
}

async function todayPage() {
  const data = await api('/tasks');
  const jump = (key) => {
    const target = $(`#task-${key}`);
    target.scrollIntoView({ block: 'start' });
    target.focus({ preventScroll: true });
  };
  // у кого есть отчёт в «Аналитике», тому повторный мастит не дублируется списком
  const report = can('analytics.report') ? data.blocks.find((b) => b.key === 'mastitis') : null;
  const blocks = data.blocks.filter((b) => b !== report);
  return [
    el('h1', {}, 'Задачи на сегодня'),
    el('p', { class: 'muted small' }, `Расчёт на ${human(data.today)}. Учёт заполнен: `,
      data.data_dates.map((d) => `${d.title} по ${human(d.date)}`).join(', '), '. Более поздние события могут быть ещё не внесены.'),
    el('div', { class: 'grid' }, blocks.map((b) => el('button', { type: 'button', class: 'card tile jump', onclick: () => jump(b.key) },
      el('span', { class: 'muted' }, b.title), el('b', {}, b.total)))),
    report ? el('p', { class: 'card report-link' }, el('a', { href: '#/analytics/health' },
      `Повторный мастит: ${report.total} — открыть отчёт →`)) : null,
    blocks.map(taskBlock),
  ];
}
