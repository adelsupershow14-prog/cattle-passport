"""QR-сканер: разбор кода с учётом ролей, наличие кнопки и окна в интерфейсе, сами QR-коды."""
import json
import shutil
import subprocess
import unittest
from html.parser import HTMLParser
from pathlib import Path

from passport.service import core, scan
from tests.test_passport import COW
from tests.test_service import Base

WEB = Path(__file__).resolve().parent.parent / 'passport' / 'web'
read = lambda name: (WEB / name).read_text(encoding='utf-8')


class ResolveTest(Base):
    def setUp(self):
        super().setUp()
        self.calf = self.value("SELECT id FROM animal WHERE inj = 'KZT100000003'")  # выбыл
        self.other = self.value("""SELECT animal_id FROM v_passport WHERE status = 'в стаде' AND animal_id <> ?""",
                                self.cow)  # не на участке оператора

    def resolve(self, user, code, target='passport'):
        return scan.resolve(self.con, user, code, target)

    def routes(self, user, code, target='passport'):
        return [m['route'] for m in self.resolve(user, code, target)['matches']]

    def test_label_link_opens_passport_for_every_role(self):
        for user in (self.zoo, self.vet, self.oper, self.boss):
            for code in (f'http://localhost:8000/#/scan/INJ%3A{COW}', f'#/animal/{self.cow}?tab=milk',
                         f'https://another-host.example/#/animal/{self.cow}', COW, f' kz t {COW[3:]} '):
                result = self.resolve(user, code)
                self.assertEqual((result['exact'], [m['route'] for m in result['matches']]),
                                 (True, [f'#/animal/{self.cow}']), (user.role, code))

    def test_fast_entry_only_for_roles_that_enter_events(self):
        for user in (self.zoo, self.vet, self.oper):
            self.assertEqual(self.routes(user, COW, 'fast'), [f'#/fast/{self.cow}'], user.role)
            self.assertEqual(self.routes(user, f'#/fast/{self.cow}'), [f'#/fast/{self.cow}'], user.role)
        for code, target in ((COW, 'fast'), (f'#/fast/{self.cow}', 'passport')):
            match = self.resolve(self.boss, code, target)['matches'][0]
            self.assertEqual(match['route'], f'#/animal/{self.cow}')
            self.assertIn('не вносит события', match['note'])

    def test_disposed_animal_goes_to_passport(self):
        match = self.resolve(self.vet, f'#/fast/{self.calf}')['matches'][0]
        self.assertEqual(match['route'], f'#/animal/{self.calf}')
        self.assertIn('недоступно', match['note'])

    def test_operator_cannot_reach_animals_outside_zone(self):
        for code in (f'#/animal/{self.other}', f'#/fast/{self.other}', '#/animal/999999'):
            with self.assertRaises(core.Forbidden):
                self.resolve(self.oper, code)
        inj = self.value('SELECT inj FROM v_passport WHERE animal_id = ?', self.other)
        name = self.value('SELECT name FROM v_passport WHERE animal_id = ?', self.other)
        for code in filter(None, (inj, f'#/scan/INJ%3A{inj}', name)):
            self.assertNotIn(self.other, [m['animal_id'] for m in self.resolve(self.oper, code)['matches']], code)
        self.assertEqual(self.resolve(self.boss, inj)['matches'][0]['animal_id'], self.other)
        with self.assertRaises(core.NotFound):
            self.resolve(self.zoo, '#/animal/999999')

    def test_manual_number_name_and_partial(self):
        self.assertEqual(self.routes(self.zoo, 'INV:1'), [f'#/animal/{self.cow}'])
        self.assertTrue(self.resolve(self.zoo, 'зорька')['exact'])
        partial = self.resolve(self.zoo, 'зорь')  # часть клички: без автоматического перехода
        self.assertFalse(partial['exact'])
        self.assertIn(self.cow, [m['animal_id'] for m in partial['matches']])
        for code in ('99999', '#/scan/INJ%3AKZT999999999', 'нет такой'):
            self.assertEqual(self.resolve(self.zoo, code)['matches'], [], code)

    def test_number_only_label(self):
        """Наклейка, напечатанная на localhost, содержит только номер."""
        self.assertEqual(self.routes(self.vet, f'INJ:{COW}'), [f'#/animal/{self.cow}'])
        self.assertEqual(self.routes(self.oper, f'INJ:{COW}', 'fast'), [f'#/fast/{self.cow}'])

    def test_foreign_codes_are_rejected(self):
        for code in ('', 'https://evil.example/login', 'javascript:alert(1)', 'data:text/html,x', 'WWW.example.kz',
                     '#/users', '#/animal/abc', '#/animal/0', '#/fast/1/delete', 'x' * 600, 'a\nb'):
            with self.assertRaises(core.Invalid, msg=repr(code)):
                self.resolve(self.boss, code)
        with self.assertRaises(core.Invalid):
            self.resolve(self.boss, COW, 'delete')

    def test_scanning_changes_nothing(self):
        before = self.count('audit_log')
        self.resolve(self.vet, COW, 'fast')
        self.assertEqual(self.count('audit_log'), before)


class Elements(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.by_id = {}
        self.scripts = []
        self.metas = {}
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if 'id' in attrs:
            self.by_id[attrs['id']] = (tag, attrs)
        if tag == 'script':
            self.scripts.append(attrs.get('src'))
        if tag == 'meta' and 'name' in attrs:
            self.metas[attrs['name']] = attrs.get('content', '')


class InterfaceTest(unittest.TestCase):
    def test_button_and_scanner_window(self):
        page = Elements(read('index.html'))
        tag, fab = page.by_id['fab']
        self.assertEqual((tag, fab['class']), ('button', 'fab'))
        self.assertIn('hidden', fab)  # на экране входа кнопки нет
        self.assertTrue(fab['aria-label'])
        self.assertEqual(page.by_id['scanner'][0], 'dialog')
        for element in ('scan-video', 'scan-status', 'scan-close', 'scan-retry', 'scan-file', 'scan-mode',
                        'scan-manual', 'scan-code', 'scan-results'):
            self.assertIn(element, page.by_id)
        self.assertIn('playsinline', page.by_id['scan-video'][1])  # иначе iPhone раскрывает видео на весь экран
        self.assertIn('scan.js', page.scripts)
        self.assertIn('viewport-fit=cover', page.metas['viewport'])

    def test_button_follows_login_state(self):
        app = read('app.js')
        self.assertIn("['#nav', '#search', '#account', '#fab']", app)
        self.assertIn('setupScanner();', app)
        self.assertIn('scan: [', app)
        self.assertIn("if (!state.me || $('#scanner').open) return;", read('scan.js'))

    def test_position_and_safe_area(self):
        css = read('style.css')
        rule = css[css.index('.fab {'):css.index('.fab:focus-visible')]
        for part in ('position: fixed', 'border-radius: 50%', 'width: 64px', 'safe-area-inset-right',
                     'safe-area-inset-bottom'):
            self.assertIn(part, rule)
        self.assertIn('body.has-fab main { padding-bottom', css)
        self.assertIn('.fab { display: none !important; }', css)  # не печатается

    def test_camera_decoder_and_fallbacks(self):
        script = read('scan.js')
        for part in ('BarcodeDetector', 'vendor/jsQR.js', "ideal: 'environment'", 'isSecureContext', 'NotAllowedError',
                     'NotFoundError', 'getTracks().forEach'):
            self.assertIn(part, script)
        self.assertNotIn('location.href = ', script)  # по адресу из QR-кода напрямую не переходим
        for name in ('jsQR.js', 'jsQR.LICENSE.txt', 'qrcode-generator.js'):
            self.assertGreater((WEB / 'vendor' / name).stat().st_size, 1000, name)
        self.assertNotIn('https://', read('index.html'))  # на демо интернет не нужен

    def test_manifest(self):
        manifest = json.loads(read('manifest.webmanifest'))
        self.assertEqual((manifest['display'], manifest['start_url']), ('standalone', '/'))
        for icon in manifest['icons']:
            self.assertTrue((WEB / icon['src']).is_file())
        self.assertIn('rel="manifest"', read('index.html'))


@unittest.skipIf(shutil.which('node') is None, 'не установлен node')
class LabelTextTest(unittest.TestCase):
    """Что записывается в наклейку: на localhost — только номер, на настоящем адресе — ссылка."""

    def test_local_address_is_not_printed(self):
        source = read('scan.js')
        part = source[source.index('const localAddress'):source.index('function qrMatrix')]
        script = part + """
            const cow = { inj: 'KZT100000001', inv: '1' };
            const at = (origin) => qrText(cow, new URL(origin));
            process.stdout.write(JSON.stringify(['http://localhost:8000', 'http://127.0.0.1:8000', 'http://[::1]:8000',
              'https://passport.example.kz'].map(at).concat(qrText({ inv: '7' }, new URL('http://localhost')))));
        """
        out = subprocess.run(['node', '-e', script], capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.assertEqual(json.loads(out.stdout), ['INJ:KZT100000001'] * 3
                         + ['https://passport.example.kz/#/scan/INJ%3AKZT100000001', 'INV:7'], out.stderr)


@unittest.skipIf(shutil.which('node') is None, 'не установлен node')
class QrRoundTripTest(unittest.TestCase):
    """Код, нарисованный генератором наклеек, читается резервным декодером."""

    def test_label_is_readable(self):
        text = f'http://localhost:8000/#/scan/INJ%3A{COW}'
        script = """
            const [vendor, text] = process.argv.slice(1);
            const qrcode = require(vendor + '/qrcode-generator.js');
            const jsQR = require(vendor + '/jsQR.js');
            const code = qrcode(0, 'M'); code.addData(text); code.make();
            const n = code.getModuleCount(), cell = 4, side = (n + 8) * cell;
            const pixels = new Uint8ClampedArray(side * side * 4).fill(255);
            for (let y = 0; y < side; y++) for (let x = 0; x < side; x++) {
              const r = Math.floor(y / cell) - 4, c = Math.floor(x / cell) - 4;
              if (r >= 0 && c >= 0 && r < n && c < n && code.isDark(r, c)) pixels.fill(0, (y * side + x) * 4, (y * side + x) * 4 + 3);
            }
            process.stdout.write(jsQR(pixels, side, side)?.data || '');
        """
        out = subprocess.run(['node', '-e', script, (WEB / 'vendor').as_posix(), text], capture_output=True,
                             text=True, encoding='utf-8', timeout=60)
        self.assertEqual(out.stdout, text, out.stderr)


if __name__ == '__main__':
    unittest.main()
