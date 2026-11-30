'use strict';
// QR-сканер и QR-наклейка. Использует el, api, qs, state, toast, route из app.js.
// Содержимое кода никуда не открывается напрямую: что показать, решает сервер (/api/scan) с учётом роли.

const scanner = { session: 0, opened: 0, stream: null, timer: null, busy: false, last: null };

const loadedScripts = {};
function loadScript(src) {
  loadedScripts[src] ||= new Promise((resolve, reject) => {
    const node = el('script', { src });
    node.onload = resolve;
    node.onerror = () => {
      delete loadedScripts[src];
      node.remove();
      reject(new Error('Не загрузился модуль распознавания QR'));
    };
    document.head.append(node);
  });
  return loadedScripts[src];
}

/** Функция «картинка → текст QR или null»: встроенный BarcodeDetector, иначе jsQR. */
async function qrReader() {
  let native = null;
  try {
    if ('BarcodeDetector' in window && (await window.BarcodeDetector.getSupportedFormats()).includes('qr_code')) {
      native = new window.BarcodeDetector({ formats: ['qr_code'] });
    }
  } catch (e) {
    native = null;
  }
  const canvas = document.createElement('canvas');
  const fallback = async (source, width, height) => {
    await loadScript('vendor/jsQR.js');
    const scale = Math.min(1, 1000 / Math.max(width, height));
    canvas.width = Math.max(1, Math.round(width * scale));
    canvas.height = Math.max(1, Math.round(height * scale));
    const context = canvas.getContext('2d', { willReadFrequently: true });
    context.drawImage(source, 0, 0, canvas.width, canvas.height);
    const image = context.getImageData(0, 0, canvas.width, canvas.height);
    return window.jsQR(image.data, image.width, image.height)?.data || null;
  };
  return async (source, width, height) => {
    if (native) {
      try {
        return (await native.detect(source))[0]?.rawValue || null;
      } catch (e) {
        native = null;
      }
    }
    return fallback(source, width, height);
  };
}

function cameraProblem(error) {
  if (!window.isSecureContext) {
    return 'Камера работает только по https или на адресе localhost, а страница открыта по обычному http.';
  }
  if (!navigator.mediaDevices?.getUserMedia) return 'Этот браузер не даёт странице доступ к камере.';
  const reasons = {
    NotAllowedError: 'Доступ к камере запрещён. Разрешите камеру для этого сайта в настройках браузера.',
    SecurityError: 'Доступ к камере запрещён настройками браузера.',
    NotFoundError: 'Камера на этом устройстве не найдена.',
    OverconstrainedError: 'Подходящая камера не найдена.',
    NotReadableError: 'Камера занята другой программой.',
  };
  return error ? reasons[error.name] || `Не удалось включить камеру: ${error.message || error.name}` : null;
}

function scanStatus(text, bad) {
  const node = $('#scan-status');
  node.textContent = text;
  node.className = bad ? 'error' : 'muted';
}

function stopCamera() {
  scanner.session += 1;
  clearTimeout(scanner.timer);
  scanner.stream?.getTracks().forEach((t) => t.stop());
  scanner.stream = null;
  $('#scan-video').srcObject = null;
  $('#scan-view').hidden = true;
}

function cameraFailed(text) {
  stopCamera();
  scanStatus(`${text} Введите номер вручную или выберите фото с QR-кодом.`, true);
  $('#scan-retry').hidden = !window.isSecureContext || !navigator.mediaDevices?.getUserMedia;
  $('#scan-code').focus();
}

async function startCamera() {
  stopCamera();
  const session = scanner.session;
  $('#scan-retry').hidden = true;
  const early = cameraProblem();
  if (early) {
    cameraFailed(early);
    return;
  }
  scanStatus('Включаем камеру… Если браузер спросит, разрешите доступ.');
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: false,
      video: { facingMode: { ideal: 'environment' } },
    });
  } catch (e) {
    if (session === scanner.session) cameraFailed(cameraProblem(e));
    return;
  }
  // пока ждали разрешения, окно могли закрыть: камеру сразу выключаем
  if (session !== scanner.session) {
    stream.getTracks().forEach((t) => t.stop());
    return;
  }
  scanner.stream = stream;
  const video = $('#scan-video');
  video.srcObject = stream;
  $('#scan-view').hidden = false;
  try {
    await video.play();
    const read = await qrReader();
    if (session !== scanner.session) return;
    scanStatus('Наведите камеру на QR-код.');
    const tick = async () => {
      if (session !== scanner.session) return;
      try {
        if (!scanner.busy && video.videoWidth) {
          const text = await read(video, video.videoWidth, video.videoHeight);
          if (session !== scanner.session) return;
          // один и тот же неподходящий код не отправляется повторно на каждом кадре
          if (text && text !== scanner.last) {
            scanner.last = text;
            await openCode(text);
          }
        }
      } catch (e) {
        if (session === scanner.session) cameraFailed(`${e.message}.`);
        return;
      }
      if (session === scanner.session) scanner.timer = setTimeout(tick, 180);
    };
    tick();
  } catch (e) {
    if (session === scanner.session) cameraFailed(cameraProblem(e));
  }
}

function matchButton(m, onclick) {
  return el(
    'button',
    { type: 'button', onclick },
    el('strong', {}, `№ ${m.inv ?? '—'} ${m.name || ''}`),
    el('div', { class: 'small' }, [m.inj || 'без ИНЖ', m.current_group, m.status].filter(Boolean).join(' · ')),
  );
}

function closeScanner() {
  stopCamera(); // сразу, не дожидаясь события close
  if ($('#scanner').open) $('#scanner').close();
}

function goTo(match) {
  closeScanner();
  if (match.note) toast(match.note);
  if (location.hash === match.route) route();
  else location.hash = match.route;
}

/** Считанный или набранный код: сразу перейти, предложить варианты или объяснить отказ. */
async function openCode(code) {
  if (scanner.busy) return;
  scanner.busy = true;
  const opened = scanner.opened; // ответ для уже закрытого окна не применяется
  const results = $('#scan-results');
  results.replaceChildren();
  try {
    const open = document.querySelector('input[name="scan-open"]:checked').value;
    const found = await api('/scan?' + qs({ code, open }));
    if (!$('#scanner').open || opened !== scanner.opened) return;
    if (found.exact && found.matches.length === 1) goTo(found.matches[0]);
    else if (found.matches.length) {
      stopCamera();
      $('#scan-retry').hidden = !!cameraProblem();
      scanStatus('Найдено несколько вариантов — выберите животное и сверьте номер.');
      results.replaceChildren(...found.matches.map((m) => matchButton(m, () => goTo(m))));
    } else scanStatus('Среди доступных вам животных ничего не найдено. Проверьте номер.', true);
  } catch (e) {
    if ($('#scanner').open) scanStatus(e.message, true);
  } finally {
    scanner.busy = false;
  }
}

async function readPhoto(file) {
  stopCamera();
  $('#scan-retry').hidden = !!cameraProblem();
  scanStatus('Ищем QR-код на картинке…');
  try {
    const bitmap = await createImageBitmap(file);
    const read = await qrReader();
    const text = await read(bitmap, bitmap.width, bitmap.height);
    bitmap.close();
    if (text) await openCode(text);
    else scanStatus('QR-код на картинке не распознан. Снимите ближе и ровнее или введите номер.', true);
  } catch (e) {
    scanStatus('Не удалось прочитать картинку. Выберите другую или введите номер.', true);
  }
}

function openScanner() {
  if (!state.me || $('#scanner').open) return;
  const mayEnter = state.me.role !== 'manager'; // руководитель события не вносит
  $('#scan-mode').hidden = !mayEnter;
  const wanted = mayEnter && document.body.dataset.page === 'fast' ? 'fast' : 'passport';
  document.querySelector(`input[name="scan-open"][value="${wanted}"]`).checked = true;
  $('#scan-code').value = '';
  $('#scan-results').replaceChildren();
  scanner.last = null;
  scanner.opened += 1;
  $('#scanner').showModal();
  startCamera();
}

function setupScanner() {
  $('#fab').addEventListener('click', openScanner);
  // событие close приходит с задержкой (и после Esc, перехода, выхода); если окно уже открыли снова, камеру не трогаем
  $('#scanner').addEventListener('close', () => {
    if (!$('#scanner').open) stopCamera();
  });
  $('#scan-close').addEventListener('click', closeScanner);
  $('#scan-retry').addEventListener('click', () => {
    scanner.last = null;
    $('#scan-results').replaceChildren();
    startCamera();
  });
  $('#scan-file').addEventListener('change', (e) => {
    const file = e.target.files[0];
    e.target.value = '';
    if (file) readPhoto(file);
  });
  $('#scan-manual').addEventListener('submit', (e) => {
    e.preventDefault();
    const code = $('#scan-code').value.trim();
    if (code) openCode(code);
    else scanStatus('Введите инв. №, ИНЖ или кличку.', true);
  });
  // свёрнутое приложение не держит камеру включённой
  document.addEventListener('visibilitychange', () => {
    if (document.hidden && scanner.stream) {
      stopCamera();
      $('#scan-retry').hidden = false;
      scanStatus('Камера остановлена, пока приложение было свёрнуто.');
    }
  });
}

/** Адрес из наклейки (#/scan/…), открытый обычной камерой телефона. */
async function scanRoute([code = '']) {
  const found = await api('/scan?' + qs({ code: `#/scan/${code}` }));
  if (found.exact && found.matches.length === 1) {
    setTimeout(() => location.replace(found.matches[0].route));
    return el('p', { class: 'muted' }, 'Открываем паспорт…');
  }
  return [
    el('h1', {}, 'Выберите животное'),
    found.matches.length
      ? el(
          'div',
          { class: 'choices' },
          found.matches.map((m) => matchButton(m, () => goTo(m))),
        )
      : el('p', { class: 'error' }, 'Среди доступных вам животных такой номер не найден.'),
  ];
}

// ---------- наклейка с QR-кодом ----------

// Адрес «этого компьютера» на чужом телефоне открыл бы сам телефон
const localAddress = (host) =>
  host === 'localhost' || host.endsWith('.localhost') || host === '[::1]' || /^127\./.test(host);

// ИНЖ не повторяется и не зависит от базы; без него — инвентарный номер.
// Пока приложение открыто только на этом компьютере, в наклейке один номер; на настоящем адресе — ссылка.
function qrText(a, place = location) {
  const number = a.inj ? `INJ:${a.inj}` : `INV:${a.inv}`;
  return localAddress(place.hostname) ? number : `${place.origin}/#/scan/${encodeURIComponent(number)}`;
}

function qrMatrix(text) {
  const code = window.qrcode(0, 'M');
  code.addData(text);
  code.make();
  const size = code.getModuleCount();
  return { size, dark: (row, column) => code.isDark(row, column) };
}

function qrSvg({ size, dark }) {
  const ns = 'http://www.w3.org/2000/svg';
  const side = size + 8; // поля по 4 модуля, без них код читается плохо
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', `0 0 ${side} ${side}`);
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', 'QR-код животного');
  const background = document.createElementNS(ns, 'rect');
  for (const [k, v] of Object.entries({ width: side, height: side, fill: '#fff' })) background.setAttribute(k, v);
  let d = '';
  for (let r = 0; r < size; r += 1) for (let c = 0; c < size; c += 1) if (dark(r, c)) d += `M${c + 4} ${r + 4}h1v1h-1z`;
  const path = document.createElementNS(ns, 'path');
  path.setAttribute('d', d);
  path.setAttribute('fill', '#000');
  svg.append(background, path);
  return svg;
}

function savePng({ size, dark }, name) {
  const cell = 10;
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = (size + 8) * cell;
  const context = canvas.getContext('2d');
  context.fillStyle = '#fff';
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.fillStyle = '#000';
  for (let r = 0; r < size; r += 1)
    for (let c = 0; c < size; c += 1) if (dark(r, c)) context.fillRect((c + 4) * cell, (r + 4) * cell, cell, cell);
  canvas.toBlob((blob) => {
    const link = el('a', { href: URL.createObjectURL(blob), download: name });
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  });
}

async function qrPage([id]) {
  const { animal: a } = await api(`/animals/${Number(id)}`);
  if (!a.inj && !a.inv) throw new Error('У животного нет номера для QR-кода');
  await loadScript('vendor/qrcode-generator.js');
  const matrix = qrMatrix(qrText(a));
  return [
    el(
      'div',
      { class: 'toolbar row' },
      el('button', { class: 'primary', onclick: () => window.print() }, 'Печать'),
      el('button', { onclick: () => savePng(matrix, `qr-${a.inv || a.inj}.png`) }, 'Скачать PNG'),
      el('a', { href: `#/animal/${a.animal_id}` }, '← к паспорту'),
    ),
    el(
      'p',
      { class: 'toolbar muted small' },
      localAddress(location.hostname)
        ? 'В коде записан номер животного: читайте его сканером внутри приложения. Ссылка, открывающаяся обычной камерой, появится, когда приложение будет доступно по сетевому адресу.'
        : `В коде ссылка на ${location.host}: она открывается и сканером приложения, и обычной камерой.`,
    ),
    el(
      'div',
      { class: 'label' },
      qrSvg(matrix),
      el('div', { class: 'num' }, `№ ${a.inv ?? '—'}`),
      el('div', {}, a.name || ''),
      el('div', {}, a.inj ? `ИНЖ ${a.inj}` : 'без ИНЖ'),
    ),
  ];
}
