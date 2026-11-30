'use strict';
// Графики аналитики на SVG без библиотек. Использует el из app.js.
// Цвета серий идут в постоянном порядке и закреплены за серией (slot), а не за её местом в списке.

const CHART_COLORS = ['#2a78d6', '#1baf7a', '#eda100', '#008300', '#4a3aa7', '#e34948'];
const CHART_HEIGHT = 230;

function svg(tag, attrs, ...children) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(attrs || {}))
    if (value !== null && value !== undefined) node.setAttribute(key, value);
  node.append(...children.flat().filter((c) => c !== null && c !== undefined));
  return node;
}

const chartNumber = (v) =>
  v === null || v === undefined ? '—' : v.toLocaleString('ru-RU', { maximumFractionDigits: 2 });
const chartShort = (v) => {
  const size = Math.abs(v);
  if (size >= 1e9) return `${chartNumber(v / 1e9)} млрд`;
  if (size >= 1e6) return `${chartNumber(v / 1e6)} млн`;
  return size >= 1e4 ? `${chartNumber(v / 1e3)} тыс.` : chartNumber(v);
};

/** Круглые деления оси: шаг 1, 2, 2.5 или 5 × степень десяти. */
function chartTicks(low, high, count = 4) {
  if (high <= low) high = low + 1;
  const raw = (high - low) / count;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = power * [1, 2, 2.5, 5, 10].find((m) => m * power >= raw);
  const ticks = [];
  for (let v = Math.floor(low / step) * step; v < high + step * 0.999; v += step) ticks.push(Number(v.toFixed(6)));
  return ticks;
}

function drawChart(block, width, tip) {
  const { labels, series, type } = block;
  const margin = { left: 58, right: 12, top: 10, bottom: 26 };
  const inner = Math.max(60, width - margin.left - margin.right);
  const height = CHART_HEIGHT - margin.top - margin.bottom;
  const known = series.flatMap((s) => s.values).filter((v) => v !== null);
  let low = 0;
  let high =
    type === 'stack'
      ? Math.max(0, ...labels.map((_, i) => series.reduce((sum, s) => sum + (s.values[i] || 0), 0)))
      : Math.max(0, ...known);
  if (type === 'line' && known.length) {
    // у линий ось не обязана начинаться с нуля: подписи это показывают
    const pad = (Math.max(...known) - Math.min(...known) || Math.abs(known[0]) || 1) * 0.15;
    low = Math.max(0, Math.min(...known) - pad);
    high = Math.max(...known) + pad;
  }
  const ticks = chartTicks(low, high);
  const [bottom, top] = [ticks[0], ticks[ticks.length - 1]];
  const slot = inner / labels.length;
  const x = (i) => margin.left + slot * (i + 0.5);
  const y = (v) => margin.top + height - ((v - bottom) / (top - bottom)) * height;
  const color = (s) => CHART_COLORS[s.slot % CHART_COLORS.length];
  const marks = [];
  if (type === 'line') {
    for (const s of series) {
      // пропуск замера разрывает линию
      let path = '';
      s.values.forEach((v, i) => {
        if (v !== null) path += `${i && s.values[i - 1] !== null ? 'L' : 'M'}${x(i)},${y(v)}`;
      });
      marks.push(
        svg('path', { d: path, fill: 'none', stroke: color(s), 'stroke-width': 2, 'stroke-linejoin': 'round' }),
      );
      s.values.forEach((v, i) => {
        if (v !== null)
          marks.push(svg('circle', { cx: x(i), cy: y(v), r: 4, fill: color(s), stroke: '#fff', 'stroke-width': 2 }));
      });
    }
  } else {
    const grouped = type === 'bars';
    const full = Math.min(grouped ? 22 * series.length : 28, slot * 0.72);
    const bar = grouped ? full / series.length : full;
    labels.forEach((_, i) => {
      let base = 0;
      series.forEach((s, j) => {
        const v = s.values[i];
        if (!v) return;
        const left = x(i) - full / 2 + (grouped ? j * bar : 0);
        const from = grouped ? 0 : base;
        const tall = y(from) - y(from + v);
        marks.push(
          svg('rect', {
            x: left + 1,
            y: y(from + v),
            width: Math.max(1, bar - 2),
            height: Math.max(0.5, tall - (!grouped && from ? 2 : 0)),
            rx: Math.min(3, bar / 3),
            fill: color(s),
          }),
        );
        base += v;
      });
    });
  }
  const every = Math.ceil(labels.length / Math.max(1, Math.floor(inner / 56)));
  const cross = svg('line', {
    y1: margin.top,
    y2: margin.top + height,
    stroke: '#5b6b75',
    'stroke-width': 1,
    visibility: 'hidden',
  });
  const picture = svg(
    'svg',
    {
      width,
      height: CHART_HEIGHT,
      viewBox: `0 0 ${width} ${CHART_HEIGHT}`,
      role: 'img',
      'aria-label': `${block.title}. Значения — в таблице под графиком.`,
    },
    ticks
      .map((t) => [
        svg('line', { x1: margin.left, x2: margin.left + inner, y1: y(t), y2: y(t), class: 'grid-line' }),
        svg('text', { x: margin.left - 6, y: y(t) + 4, 'text-anchor': 'end', class: 'axis' }, chartShort(t)),
      ])
      .flat(),
    marks,
    labels.map((label, i) =>
      (labels.length - 1 - i) % every
        ? null
        : svg('text', { x: x(i), y: CHART_HEIGHT - 8, 'text-anchor': 'middle', class: 'axis' }, label),
    ),
    cross,
  );
  const show = (event) => {
    const box = picture.getBoundingClientRect();
    const i = Math.min(labels.length - 1, Math.max(0, Math.floor((event.clientX - box.left - margin.left) / slot)));
    cross.setAttribute('x1', x(i));
    cross.setAttribute('x2', x(i));
    cross.setAttribute('visibility', 'visible');
    tip.replaceChildren(
      el('strong', {}, labels[i]),
      ...series.map((s) =>
        el(
          'span',
          {},
          el('i', { style: `background:${color(s)}` }),
          `${s.name}: ${chartNumber(s.values[i])} ${block.unit}`,
        ),
      ),
    );
    tip.hidden = false;
    tip.style.left = `${Math.min(Math.max(0, x(i) + 10), Math.max(0, width - tip.offsetWidth))}px`;
  };
  picture.addEventListener('pointermove', show);
  picture.addEventListener('pointerdown', show);
  picture.addEventListener('pointerleave', () => {
    tip.hidden = true;
    cross.setAttribute('visibility', 'hidden');
  });
  return picture;
}

/** Карточка графика: легенда (для двух и более серий), сам график и те же числа таблицей. */
function chartCard(block) {
  const empty = !block.labels.length || block.series.every((s) => s.values.every((v) => !v));
  const head = [
    el('h3', {}, block.title, block.unit ? el('span', { class: 'muted small' }, `, ${block.unit}`) : null),
    block.note ? el('p', { class: 'muted small' }, block.note) : null,
  ];
  if (empty)
    return el(
      'section',
      { class: 'card chart', id: `block-${block.id}` },
      head,
      el('p', { class: 'empty' }, 'Нет данных за период'),
    );
  const numbers = el(
    'details',
    { class: 'how' },
    el('summary', {}, 'Таблица значений'),
    el(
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
            el('th', {}, ''),
            block.series.map((s) => el('th', {}, s.name)),
          ),
        ),
        el(
          'tbody',
          {},
          block.labels.map((label, i) =>
            el(
              'tr',
              {},
              el('td', {}, label),
              block.series.map((s) => el('td', {}, chartNumber(s.values[i]))),
            ),
          ),
        ),
      ),
    ),
  );
  if (block.type === 'rank') {
    const max = Math.max(1, ...block.series[0].values);
    return el(
      'section',
      { class: 'card chart', id: `block-${block.id}` },
      head,
      block.labels.map((label, i) =>
        el(
          'div',
          { class: 'bar', title: `${label}: ${block.series[0].values[i]}` },
          el('span', {}, label),
          el('span', {}, el('i', { style: `width:${(100 * block.series[0].values[i]) / max}%` })),
          el('span', {}, block.series[0].values[i]),
        ),
      ),
    );
  }
  const legend =
    block.series.length > 1
      ? el(
          'p',
          { class: 'legend small' },
          block.series.map((s) =>
            el('span', {}, el('i', { style: `background:${CHART_COLORS[s.slot % CHART_COLORS.length]}` }), s.name),
          ),
        )
      : null;
  const tip = el('div', { class: 'tip', hidden: true });
  const plot = el('div', { class: 'plot' });
  let drawn = 0;
  new ResizeObserver(() => {
    const width = Math.round(plot.clientWidth);
    if (!width || width === drawn) return;
    drawn = width;
    plot.replaceChildren(drawChart(block, width, tip), tip);
  }).observe(plot);
  return el('section', { class: 'card chart', id: `block-${block.id}` }, head, legend, plot, numbers);
}
