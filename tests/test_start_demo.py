"""Запуск демо на чистой копии проекта: без баз, с книгой Excel, с битым файлом."""
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from passport import importer
from scripts import make_demo_file, start_demo
from tests.test_passport import book

ROOT = Path(__file__).resolve().parent.parent


def write_book(path):
    """Тестовая книга в настоящем файле .xlsx."""
    data = book()
    sheets = {name: [columns] + [[row.get(c) for c in columns] for _, row in data.get(name, [])]
              for name, columns in importer.SHEETS.items()}
    make_demo_file.write_xlsx(path, sheets)


class StartDemoTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.said = []

    def prepare(self, excel=None):
        return start_demo.prepare(self.root, excel, self.said.append)

    def test_no_data_explains_what_to_do(self):
        with self.assertRaises(start_demo.Stop) as caught:
            self.prepare()
        self.assertIn('в репозиторий не входит', str(caught.exception))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_creates_base_from_excel_next_to_project(self):
        write_book(self.root / 'Кейс 1. Набор данных.xlsx')
        (self.root / 'demo_import.xlsx').write_bytes(b'x')  # служебная книга источником не считается
        target = self.prepare()
        self.assertTrue(target.is_file())
        self.assertFalse((self.root / 'demo.db.partial').exists())
        self.assertTrue(any('Загружено строк' in line for line in self.said))

    def test_given_file_and_existing_base(self):
        elsewhere = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, elsewhere, True)
        write_book(elsewhere / 'данные.xlsx')
        target = self.prepare(str(elsewhere / 'данные.xlsx'))
        before = target.stat().st_mtime_ns, target.stat().st_size
        self.assertEqual(self.prepare(str(elsewhere / 'данные.xlsx')), target)
        self.assertEqual((target.stat().st_mtime_ns, target.stat().st_size), before)  # повторный запуск не трогает базу

    def test_wrong_file_leaves_no_half_made_base(self):
        (self.root / 'чужой.xlsx').write_bytes(b'not an excel file')
        with self.assertRaises(start_demo.Stop):
            self.prepare()
        self.assertEqual([p.name for p in self.root.iterdir()], ['чужой.xlsx'])

    def test_several_files_are_not_guessed(self):
        for name in ('a.xlsx', 'b.xlsx'):
            (self.root / name).write_bytes(b'x')
        with self.assertRaises(start_demo.Stop) as caught:
            self.prepare()
        self.assertIn('несколько книг', str(caught.exception))
        write_book(self.root / 'Кейс 1.xlsx')
        self.assertEqual(start_demo.find_excel(self.root).name, 'Кейс 1.xlsx')


class DocumentsTest(unittest.TestCase):
    def test_instructions_work_on_a_clean_copy(self):
        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        self.assertNotIn('rrdownload', readme)  # личных путей нет
        self.assertNotIn('Copy-Item passport.db', readme)
        for part in ('Download ZIP', 'requirements.txt', 'start-demo.cmd', 'не входят', 'scripts/start_demo.py'):
            self.assertIn(part, readme)

    def test_cmd_file(self):
        data = (ROOT / 'start-demo.cmd').read_bytes()
        data.decode('ascii')  # кириллица в cmd-файле ломает разбор строк
        self.assertEqual(len(re.findall(rb'(?<!\r)\n', data)), 0)
        self.assertIn(b'scripts\\start_demo.py %*', data)
        self.assertIn('*.cmd text eol=crlf', (ROOT / '.gitattributes').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
