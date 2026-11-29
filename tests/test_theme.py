"""Оформление: локальные картинки с безопасным запасным вариантом, контраст, печать."""
import re
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / 'passport' / 'web'
read = lambda name: (WEB / name).read_text(encoding='utf-8')
IMAGES = ('cow.png', 'cloud.png')


def contrast(first, second):
    """Контраст двух цветов #rrggbb по WCAG."""
    def light(color):
        parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in parts]
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    high, low = sorted((light(first), light(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


class ThemeTest(unittest.TestCase):
    def setUp(self):
        self.css = read('style.css')
        self.colors = dict(re.findall(r'--([a-z-]+): (#[0-9a-f]{6});', self.css))
        self.colors['white'] = '#ffffff'

    def test_images_come_only_from_css(self):
        """Фон CSS при отсутствии файла просто не рисуется — «битых картинок» не бывает."""
        for name in IMAGES:
            self.assertEqual(self.css.count(f'url("assets/{name}")'), 1, name)
        self.assertEqual(re.findall(r'url\((?!"assets/)', self.css), [])  # ни внешних, ни прочих адресов
        for page in ('index.html', 'app.js', 'fast.js', 'scan.js', 'document.js'):
            self.assertNotRegex(read(page), r"<img\b|el\('img'", page)
        self.assertNotIn('mask-image', self.css)  # без файла маска залила бы блок сплошным цветом

    def test_sky_color_is_the_fallback(self):
        self.assertEqual(self.colors['sky'], '#beecff')
        self.assertIn('html { background: var(--sky); }', self.css)
        self.assertNotIn('sky.jpg', self.css)  # статичной картинки на фоне больше нет
        self.assertNotIn('body::before', self.css)

    def test_attached_images_are_in_place(self):
        for name in IMAGES:
            path = WEB / 'assets' / name
            if path.exists():  # приложение обязано работать и без картинок
                self.assertEqual(path.read_bytes()[1:4], b"PNG", name)

    def test_text_contrast(self):
        for text, back in (('ink', 'white'), ('ink', 'sky'), ('muted', 'white'), ('muted', 'sky'), ('accent', 'white'),
                           ('accent-ink', 'accent'), ('accent-ink', 'accent-hover'), ('error-ink', 'white')):
            front = self.colors.get(text, '#ffffff')
            self.assertGreaterEqual(contrast(front, self.colors[back]), 4.5, (text, back))

    def test_control_states(self):
        for part in ('button:hover:not(:disabled)', 'button:active:not(:disabled)', 'button:disabled',
                     'button.primary:hover:not(:disabled)', ':focus-visible', '.fab:hover:not(:disabled)',
                     'nav a.active', '.badge.critical', '.badge.gap', '.badge.good'):
            self.assertIn(part, self.css)

    def test_print_is_clean(self):
        printed = self.css[self.css.index('@media print'):]
        self.assertIn('.sky, main > h1::after { display: none; }', printed)
        self.assertIn('html, body { background: #fff', printed)

    def rule(self, selector):
        return re.search(r'^' + re.escape(selector) + r' \{([^}]*)\}', self.css, re.M)[1]

    def test_background_layer_stays_behind(self):
        page = read('index.html')
        self.assertIn('<div id="sky" class="sky" aria-hidden="true">', page)
        self.assertLess(page.index('id="sky"'), page.index('<header>'))
        layer = self.rule('.sky')
        for part in ('position: fixed', 'inset: 0', 'pointer-events: none', 'z-index: 0', 'overflow: hidden'):
            self.assertIn(part, layer)
        self.assertIn('header, main { position: relative; z-index: 1; }', self.css)
        self.assertNotIn('header { position: static', self.css)  # иначе шапка окажется под фоном

    def test_objects_move_one_way_without_jumps(self):
        self.assertIn('@keyframes drift { from { transform: translate3d(-100%, 0, 0); } '
                      'to { transform: translate3d(100vw, 0, 0); } }', self.css)
        self.assertIn('animation: drift var(--time) linear var(--delay) infinite', self.rule('.drift'))
        items = re.findall(r'<span class="drift (cloud|cow)" style="([^"]+)"', read('index.html'))
        self.assertGreaterEqual(sum(kind == 'cloud' for kind, _ in items), 4)
        self.assertGreaterEqual(sum(kind == 'cow' for kind, _ in items), 3)
        values = [dict(re.findall(r'--([a-z]+):(-?[\d.]+)', style)) for _, style in items]
        for name in ('w', 'time', 'alpha'):  # разные масштаб, скорость и прозрачность
            self.assertGreaterEqual(len({v[name] for v in values}), 5, name)
        for v in values:
            self.assertGreaterEqual(float(v['time']), 60)  # без мельтешения
            self.assertLess(float(v['delay']), 0)  # объекты на экране с первой секунды

    def test_cows_fly_head_first(self):
        self.assertIn('scale: -1 1', self.rule('.drift.cow::before'))  # картинка смотрит влево, движение — вправо

    def test_reduced_motion_stops_everything(self):
        block = self.css[self.css.index('@media (prefers-reduced-motion: reduce)'):]
        self.assertIn('.drift, .drift.cow::before { animation: none;', block[:400])
        self.assertIn('transform: translate3d(var(--x), 0, 0)', self.rule('.drift'))

    def test_panels_stay_readable_over_moving_objects(self):
        """Даже над чёрным пятном коровы приглушённый текст на панели и карточке читается."""
        for selector in ('panel', 'card'):
            alpha = float(re.search(rf'--{selector}: rgb\(255 255 255 / (\.\d+)\)', self.css)[1])
            worst = '#' + f'{round(255 * alpha):02x}' * 3
            self.assertGreaterEqual(contrast(self.colors['muted'], worst), 4.5, selector)

    def test_app_colors(self):
        self.assertIn('content="#beecff"', read('index.html'))
        self.assertIn('"theme_color": "#beecff"', read('manifest.webmanifest'))


if __name__ == '__main__':
    unittest.main()
