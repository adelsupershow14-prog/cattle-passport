"""Документация для проверяющих: схема БД, README и правила для агентов не расходятся с кодом."""
import re
import unittest
from pathlib import Path

from passport import db
from scripts import describe_schema

ROOT = Path(__file__).resolve().parent.parent
read = lambda name: (ROOT / name).read_text(encoding='utf-8')


class SchemaDocTest(unittest.TestCase):
    def setUp(self):
        self.con = db.connect(':memory:')
        self.tables = describe_schema.structure(self.con)

    def tearDown(self):
        self.con.close()

    def test_every_table_view_and_column_is_described(self):
        listed = {t for items in describe_schema.SECTIONS.values() for t in items}
        self.assertEqual(listed, set(self.tables))
        views = {r[0] for r in self.con.execute("SELECT name FROM sqlite_master WHERE type = 'view'")}
        self.assertEqual(views, set(describe_schema.VIEWS))
        missing = [(t, c['name']) for t, (columns, _, _) in self.tables.items() for c in columns
                   if not describe_schema.description(t, c['name'])]
        self.assertEqual(missing, [])

    def test_document_is_up_to_date(self):
        self.assertEqual(read('docs/DATABASE.md'), describe_schema.render(),
                         'выполните: python scripts/describe_schema.py')


class ReadmeTest(unittest.TestCase):
    def test_required_sections_come_before_instructions(self):
        readme = read('README.md')
        for title in ('## Технологии и почему они выбраны', '## База данных', '## Структура проекта'):
            self.assertLess(readme.index(title), readme.index('## Запуск демо'), title)
        self.assertIn('(docs/DATABASE.md)', readme)
        self.assertIn('ORM', readme)

    def test_structure_lists_every_source_file(self):
        readme = read('README.md')
        for folder in ('passport', 'passport/service', 'passport/analytics', 'passport/web', 'scripts'):
            for path in (ROOT / folder).iterdir():
                if path.suffix in ('.py', '.js') and path.name != '__init__.py':
                    self.assertIn(path.name, readme, path)

    def test_links_lead_to_existing_files(self):
        for name in ('README.md', 'AGENTS.md', 'CLAUDE.md', 'ARCHITECTURE.md'):
            for target in re.findall(r'\]\(([^)#:]+)(?:#[^)]*)?\)', read(name)):
                self.assertTrue((ROOT / target).exists(), (name, target))

    def test_agent_rules_are_published(self):
        self.assertIn('AGENTS.md', read('CLAUDE.md'))
        self.assertIn('python -m unittest', read('AGENTS.md'))


if __name__ == '__main__':
    unittest.main()
