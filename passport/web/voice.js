'use strict';
// Голосовой ввод на экране «Быстрое внесение»: фраза → разбор на сервере → заполненная форма.
// Здесь ничего не сохраняется: запись создаёт только кнопка сохранения самой формы.

const SPEECH_ERRORS = {
  'not-allowed': 'Доступ к микрофону запрещён. Разрешите его для этого сайта или введите фразу текстом.',
  'service-not-allowed': 'Браузер не разрешил распознавание речи. Введите фразу текстом.',
  'audio-capture': 'Микрофон не найден. Подключите его или введите фразу текстом.',
  network: 'Распознаванию речи нужен интернет. Введите фразу текстом: разбор работает без него.',
  'no-speech': 'Речь не услышана. Нажмите кнопку и скажите фразу ещё раз.',
  'language-not-supported': 'Этот браузер не распознаёт русскую речь. Введите фразу текстом.',
};
const SILENCE_MS = 4000;
const MIC_PATH =
  'M12 14a3 3 0 0 0 3-3V5a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.92V21h2v-3.08A7 7 0 0 0 19 11z';

const speech = { active: null };

function stopSpeech() {
  if (speech.active) speech.active.abort();
  speech.active = null;
}
window.addEventListener('hashchange', stopSpeech);

function micIcon() {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  for (const [k, v] of Object.entries({
    viewBox: '0 0 24 24',
    width: '26',
    height: '26',
    fill: 'currentColor',
    'aria-hidden': 'true',
  }))
    svg.setAttribute(k, v);
  const path = document.createElementNS(ns, 'path');
  path.setAttribute('d', MIC_PATH);
  svg.append(path);
  return svg;
}

/** Примеры для роли. Номер берётся из открытой карточки, чтобы пример сразу работал. */
function voiceExamples(role, inv) {
  const cow = inv || '1055';
  return (
    {
      vet: [
        `Корова ${cow}, мастит левой передней четверти, препарат Мастиет форте, курс 3 дня, ожидание по молоку 5 дней`,
        `Корова ${cow} выздоровела`,
        `Корова ${cow}, вакцинация против ящура, серия 12-26`,
      ],
      zootech: [
        `Перевести корову ${cow} в группу Раздой`,
        `Корова ${inv || '1001'}, осеменение, бык Арлан, по наблюдению`,
        `Корова ${inv || '1001'}, УЗИ, стельная`,
      ],
      operator: [
        `Корова ${cow}, контрольная дойка 25,5 литра, жир 3,8, белок 3,2`,
        `Корова ${inv || '1194'} отелилась, лёгкий отёл, тёлочка номер 9001, вес 35 килограмм`,
      ],
    }[role] || []
  );
}

/**
 * Панель голосового ввода. onResult(разбор) заполняет форму; context() — id открытой карточки.
 * Возвращает один и тот же узел, пока экран не перерисован целиком: фраза не теряется.
 */
function voicePanel({ context, onResult }) {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  const status = el('p', { class: 'voice-status', role: 'status', 'aria-live': 'polite' });
  const heard = el('p', { class: 'voice-heard', 'aria-live': 'polite', hidden: true });
  const answer = el('div', { class: 'voice-answer', 'aria-live': 'polite' });
  const phrase = el('textarea', {
    rows: 2,
    maxlength: 500,
    'aria-label': 'Фраза для разбора',
    placeholder: 'Например: корова 1055 выздоровела',
  });
  const label = el('span', {}, 'Голосовой ввод');
  const mic = el('button', { type: 'button', class: 'primary voice-mic', 'aria-pressed': 'false' }, micIcon(), label);
  const examples = el('div', { class: 'stack' });
  const manual = el(
    'details',
    { class: 'voice-manual' },
    el('summary', {}, 'Вставить / проверить фразу'),
    phrase,
    el('button', { type: 'button', class: 'voice-run', onclick: () => run(phrase.value) }, 'Разобрать фразу'),
    el('p', { class: 'muted small' }, 'Примеры — нажмите, чтобы подставить:'),
    examples,
  );
  manual.addEventListener('toggle', () => {
    if (!manual.open) return;
    examples.replaceChildren(
      ...voiceExamples(state.me.role, context()?.inv).map((text) =>
        el(
          'button',
          {
            type: 'button',
            class: 'voice-example',
            onclick: () => {
              phrase.value = text;
              phrase.focus();
            },
          },
          text,
        ),
      ),
    );
  });

  const fail = (message) => {
    status.textContent = message;
    status.classList.add('error');
    manual.open = true;
  };
  const say = (message) => {
    status.textContent = message;
    status.classList.remove('error');
  };

  let ticket = 0;
  async function run(text, animalId) {
    const mine = ++ticket;
    if (!text.trim()) {
      fail('Произнесите или введите фразу.');
      return;
    }
    say('Разбираю фразу…');
    answer.replaceChildren();
    try {
      const result = await api('/fast/voice', {
        method: 'POST',
        body: { text, animal_id: animalId ?? context()?.animal_id ?? null },
      });
      if (mine !== ticket) return;
      say('');
      const warnings = result.warnings.map((w) => el('p', { class: 'voice-warning' }, w));
      if (result.animal) {
        if (!result.scenario) answer.replaceChildren(...warnings);
        await onResult(result);
      } else {
        answer.replaceChildren(
          ...warnings,
          ...result.matches.map((a) =>
            el(
              'button',
              {
                type: 'button',
                class: 'big',
                onclick: () => {
                  answer.replaceChildren();
                  onResult({
                    ...result,
                    animal: a,
                    warnings: result.warnings.filter((w) => !w.startsWith('Подходит несколько')),
                  });
                },
              },
              el('strong', {}, `№ ${a.inv}`),
              ` ${a.name || ''} · ${a.current_group || 'без группы'}`,
            ),
          ),
        );
      }
    } catch (e) {
      if (mine === ticket) fail(e.message);
    }
  }

  function listen() {
    if (speech.active) {
      speech.active.stop();
      return;
    }
    if (!window.isSecureContext) {
      fail('Микрофон работает только по https или на localhost. Введите фразу текстом.');
      return;
    }
    const recognition = new Recognition();
    Object.assign(recognition, { lang: 'ru-RU', interimResults: true, continuous: true, maxAlternatives: 1 });
    let text = '',
      problem = null,
      silence = null;
    const quiet = () => {
      clearTimeout(silence);
      silence = setTimeout(() => recognition.stop(), SILENCE_MS * 2);
    };
    recognition.onresult = (event) => {
      text = Array.from(event.results, (r) => r[0].transcript)
        .join(' ')
        .trim();
      heard.textContent = text;
      heard.hidden = !text;
      clearTimeout(silence);
      silence = setTimeout(() => recognition.stop(), SILENCE_MS);
    };
    recognition.onerror = (event) => {
      if (event.error !== 'aborted') problem = event.error;
    };
    recognition.onend = () => {
      clearTimeout(silence);
      const cancelled = speech.active !== recognition; // ушли с экрана: ничего не разбираем
      if (!cancelled) speech.active = null;
      mic.classList.remove('listening');
      mic.setAttribute('aria-pressed', 'false');
      label.textContent = 'Голосовой ввод';
      if (cancelled || !mic.isConnected) return;
      phrase.value = text || phrase.value;
      if (text) run(text);
      else fail(SPEECH_ERRORS[problem || 'no-speech'] || 'Не удалось распознать речь. Введите фразу текстом.');
    };
    try {
      recognition.start();
    } catch (e) {
      fail('Не удалось включить микрофон. Введите фразу текстом.');
      return;
    }
    speech.active = recognition;
    heard.hidden = true;
    answer.replaceChildren();
    mic.classList.add('listening');
    mic.setAttribute('aria-pressed', 'true');
    label.textContent = 'Остановить';
    say('Слушаю…');
    quiet();
  }

  mic.addEventListener('click', listen);
  if (!Recognition) {
    mic.disabled = true;
    fail('Этот браузер не распознаёт речь (подойдут Chrome, Edge или Safari). Введите фразу текстом.');
  }
  return el(
    'section',
    { class: 'card voice' },
    mic,
    status,
    heard,
    answer,
    manual,
    el(
      'p',
      { class: 'muted small' },
      'Голос только заполняет форму — проверьте и сохраните сами. Речь распознаёт браузер: ' +
        'он может отправлять звук на серверы своего производителя. Разбор текста идёт на сервере приложения.',
    ),
  );
}

/** Заполнить поля формы сценария и подсветить их; вернуть подписи заполненных и обязательных пустых. */
function fillVoice(form, result) {
  const container = (node) => node.closest('.field, .check, fieldset') || node;
  const title = (box) => (box.querySelector('legend, .field > span') || box).textContent.replace(/\s*\(.*$/, '').trim();
  const nodes = (name) => {
    const found = form.elements[name];
    return !found ? [] : found instanceof RadioNodeList ? [...found] : [found];
  };
  const filled = [];
  const put = (name, value) => {
    if (name === 'sex2' && !form.elements.sex2)
      [...form.querySelectorAll('button')].find((b) => b.textContent.startsWith('+ Двойня'))?.click();
    const list = nodes(name);
    if (!list.length) return;
    let target = list[0];
    if (target.type === 'radio') {
      target = list.find((n) => n.value === String(value));
      if (!target) return;
      target.checked = true;
    } else if (target.type === 'checkbox') target.checked = !!value;
    else target.value = value;
    const box = container(target);
    box.classList.add('voiced');
    filled.push(title(box));
    form.dispatchEvent(new Event('change')); // пересчитать подсказку срока и список результатов
  };
  const { fields } = result;
  // вид мероприятия первым: он подставляет препарат и серию по умолчанию и открывает выбор результата
  if (fields.type) put('type', fields.type);
  for (const [name, value] of Object.entries(fields)) if (name !== 'type') put(name, value);
  const empty = result.missing
    .map((name) => nodes(name)[0])
    .filter(Boolean)
    .map((n) => title(container(n)));
  const clear = (e) => {
    if (e.isTrusted) container(e.target).classList.remove('voiced');
  }; // поправил человек
  form.addEventListener('input', clear);
  form.addEventListener('change', clear);
  return { filled: [...new Set(filled)], empty };
}

/** Применить разбор к открытой форме: подсветка, сводка и кнопка «Сохранить в паспорт». */
function showVoiceSummary(form, result, inv) {
  const { filled, empty } = fillVoice(form, result);
  form.querySelector('.save').textContent = `Сохранить в паспорт — № ${inv}`;
  form.querySelector('.voice-summary')?.remove();
  form.querySelector('h2').after(
    el(
      'div',
      { class: 'voice-summary', role: 'status' },
      el('p', {}, filled.length ? `Заполнено из фразы: ${filled.join(', ')}.` : 'Из фразы заполнить поля не удалось.'),
      empty.length ? el('p', { class: 'voice-warning' }, `Осталось заполнить: ${empty.join(', ')}.`) : null,
      result.warnings.map((w) => el('p', { class: 'voice-warning' }, w)),
      el(
        'p',
        { class: 'muted small' },
        `Фраза: «${result.text}». Запись ещё не сохранена: проверьте поля и нажмите кнопку внизу.`,
      ),
    ),
  );
}
