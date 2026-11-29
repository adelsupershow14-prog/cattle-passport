"""Голосовой ввод: разбор типовых фраз, права ролей, отсутствие записи без подтверждения, интерфейс."""
import datetime as dt
import unittest
from pathlib import Path

from passport.service import core, events, fast, voice
from tests.test_service import Base

WEB = Path(__file__).resolve().parent.parent / 'passport' / 'web'
read = lambda name: (WEB / name).read_text(encoding='utf-8')
TODAY = dt.date.today()


class VoiceCase(Base):
    """Корова из тестовой книги получает инв. № 1055, чтобы фразы выглядели как в жизни."""

    def setUp(self):
        super().setUp()
        self.con.execute("INSERT INTO session_ctx SELECT 1, id, 'api', NULL, 'тест' FROM app_user WHERE login = 'zoo'")
        self.con.execute("UPDATE animal_identifier SET value = '1055' WHERE animal_id = ? AND kind = 'INV'", (self.cow,))
        self.con.execute('DELETE FROM session_ctx')

    def say(self, user, text, **extra):
        return voice.parse(self.con, user, {'text': text, **extra})

    def filled(self, user, text, scenario):
        result = self.say(user, text)
        self.assertEqual((result['animal'] and result['animal']['animal_id'], result['scenario']),
                         (self.cow, scenario), (text, result['warnings']))
        return result['fields']


class NumberTest(unittest.TestCase):
    def test_spoken_numbers(self):
        for words, expected in (('тысяча пятьдесят пять', '1055'), ('две тысячи девятьсот девяносто девять', '2999'),
                                ('двадцать пять', '25'), ('десять пятьдесят пять', '10 55'), ('пять дней', '5 дней'),
                                ('двенадцать три', '12 3'), ('ноль', '0')):
            self.assertEqual(' '.join(voice.digits(words.split())), expected, words)

    def test_decimals(self):
        self.assertIn('25.5', voice.clean('удой 25,5 литра'))
        self.assertIn('25.5', voice.clean('удой двадцать пять запятая пять'))
        self.assertIn('25.5', voice.clean('удой двадцать пять с половиной'))


class VetTest(VoiceCase):
    def test_example_mastitis(self):
        fields = self.filled(self.vet, 'Корова 1055, мастит левой передней четверти, ожидание по молоку 5 дней', 'health')
        self.assertEqual(fields, {'diagnosis': 'Мастит', 'udder_quarter': 'п/л', 'milk_hold_days': 5})
        result = self.say(self.vet, 'Корова 1055, мастит левой передней четверти, ожидание по молоку 5 дней')
        self.assertEqual(result['missing'], ['drug'])  # препарат не назван: не придумываем

    def test_spoken_words_drug_course_and_comment(self):
        fields = self.filled(self.vet, 'вчера корова тысяча пятьдесят пять мастит задней правой четверти препарат '
                             'Мастиет форте курс три дня ожидание по молоку пять дней комментарий отёк, перевести в раздой',
                             'health')
        self.assertEqual(fields, {'date': (TODAY - dt.timedelta(days=1)).isoformat(), 'diagnosis': 'Мастит',
                                  'udder_quarter': 'з/п', 'drug': 'Мастиет форте', 'course_days': 3,
                                  'milk_hold_days': 5, 'note': 'отёк, перевести в раздой'})

    def test_example_recovery(self):
        self.assertEqual(self.say(self.vet, 'Корова 1055 выздоровела')['scenario'], 'recovery')
        events.add_event(self.con, self.vet, self.cow, 'health', {'date': TODAY.isoformat(), 'diagnosis': 'Мастит',
                         'drug': 'X', 'course_days': 1, 'milk_hold_days': 0})
        fields = self.filled(self.vet, 'Корова 1055 выздоровела от мастита', 'recovery')
        self.assertEqual(fields['case_id'], self.value('SELECT max(id) FROM health_case'))

    def test_procedures(self):
        fields = self.filled(self.vet, 'корова 1055 исследование на лейкоз отрицательно', 'vet_procedure')
        self.assertEqual(fields['result'], 'NEG')
        self.assertIn('ейкоз', fields['type'])

    def test_pregnancy_loss_is_a_diagnosis(self):
        fields = self.filled(self.vet, 'корова 1055 прерывание стельности препарат окситоцин без ожидания', 'health')
        self.assertEqual((fields['diagnosis'], fields['milk_hold_days']), ('Прерывание стельности', 0))


class ZootechTest(VoiceCase):
    def test_example_movement(self):
        for text in ('Перевести корову 1055 в группу Сухостой', 'переведи 1055 в сухостой'):
            self.assertEqual(self.filled(self.zoo, text, 'movement'), {'to_group': 'Сухостой'})
        result = self.say(self.zoo, 'Перевести корову 1055 в группу Раздой')
        self.assertEqual(result['scenario'], 'movement')
        self.assertTrue(any('уже в группе' in w for w in result['warnings']))

    def test_insemination_and_pregnancy(self):
        fields = self.filled(self.zoo, 'корова 1055 осеменение бык Арлан по наблюдению техник Иванов', 'insemination')
        self.assertEqual(fields, {'bull_id': self.value("SELECT id FROM bull WHERE name = 'Арлан'"),
                                  'heat_method': 'наблюдение', 'technician': 'Иванов'})
        self.assertEqual(self.filled(self.zoo, 'корова 1055 узи не стельная', 'pregnancy_check'), {'result': 'OPEN'})
        self.assertEqual(self.filled(self.zoo, 'корова 1055 узи стельная', 'pregnancy_check'), {'result': 'PREGNANT'})


class OperatorTest(VoiceCase):
    def test_milk(self):
        fields = self.filled(self.oper, 'Корова 1055 контрольная дойка 25,5 литра жир 3 и 8 белок 3,2 соматика 180',
                             'milk_test')
        self.assertEqual(fields, {'milk_kg': 25.5, 'fat_pct': 3.8, 'protein_pct': 3.2, 'scc': 180})

    def test_calving_with_twins(self):
        fields = self.filled(self.oper, 'корова 1055 отел с помощью бычок номер 3001 вес 40 телочка мертворожденная '
                             'задержание последа', 'calving')
        self.assertEqual(fields, {'ease': 'с помощью', 'retained_placenta': True, 'sex1': 'M', 'inv1': '3001',
                                  'weight1': 40, 'sex2': 'F', 'dead2': True})


class RightsAndSafetyTest(VoiceCase):
    def test_forbidden_action_is_not_substituted(self):
        for user, text in ((self.zoo, 'Корова 1055, мастит, ожидание по молоку 5 дней'),
                           (self.oper, 'корова 1055 вакцинация против ящура'),
                           (self.vet, 'Перевести корову 1055 в группу Раздой'),
                           (self.vet, 'корова 1055 удой 20 литров'),
                           (self.oper, 'корова 1055 выздоровела')):
            result = self.say(user, text)
            self.assertEqual((result['scenario'], result['fields']), (None, {}), (user.role, text))
            self.assertTrue(any('недоступно вашей роли' in w for w in result['warnings']), (user.role, text))

    def test_second_action_is_reported(self):
        result = self.say(self.vet, 'корова 1055 мастит и перевести в госпиталь')
        self.assertEqual(result['scenario'], 'health')
        self.assertTrue(any('Перевод' in w for w in result['warnings']))

    def test_every_parsed_scenario_belongs_to_role(self):
        phrases = ('осеменение', 'узи стельная', 'перевести в сухостой', 'отел', 'удой 20', 'выздоровела',
                   'мастит', 'вакцинация против ящура')
        for user in (self.zoo, self.vet, self.oper):
            allowed = {k for k, _ in fast.SCENARIOS[user.role]}
            for text in phrases:
                self.assertIn(self.say(user, 'корова 1055 ' + text)['scenario'], allowed | {None}, (user.role, text))

    def test_manager_cannot_use_it(self):
        with self.assertRaises(core.Forbidden):
            self.say(self.boss, 'корова 1055 выздоровела')

    def test_operator_zone(self):
        self.con.execute('DELETE FROM user_group')
        outsider = core.get_user(self.con, 'oper')
        self.con.execute('DELETE FROM audit_log WHERE user_id = ?', (outsider.id,))
        result = self.say(outsider, 'корова 1055 удой 20')
        self.assertEqual((result['animal'], result['matches']), (None, []))
        with self.assertRaises(core.Forbidden):
            self.say(outsider, 'удой 20', animal_id=self.cow)

    def test_open_card_is_used_only_when_animal_not_named(self):
        result = self.say(self.vet, 'выздоровела', animal_id=self.cow)
        self.assertEqual((result['animal']['animal_id'], result['from_context']), (self.cow, True))
        self.assertTrue(any('открытая карточка' in w for w in result['warnings']))
        other = self.say(self.vet, 'корова 99999 выздоровела', animal_id=self.cow)
        self.assertIsNone(other['animal'])  # назван другой номер: открытую корову не подставляем

    def test_name_and_unknown(self):
        self.assertEqual(self.say(self.vet, 'Зорька хромает')['animal']['animal_id'], self.cow)
        result = self.say(self.vet, 'что-то непонятное')
        self.assertEqual((result['animal'], result['scenario']), (None, None))

    def test_input_checks(self):
        for text in ('', '   ', 'а' * 501, None, 5):
            with self.assertRaises(core.Invalid):
                self.say(self.vet, text)

    def test_parsing_never_writes(self):
        count = lambda: [self.count(t) for t in ('audit_log', 'health_case', 'movement', 'milk_test', 'fast_entry')]
        before = count()
        self.say(self.vet, 'корова 1055 мастит препарат X курс 1 ожидание 3')
        self.say(self.zoo, 'перевести корову 1055 в сухостой')
        self.say(self.oper, 'корова 1055 удой 25')
        self.assertEqual(count(), before)

    def test_parsed_fields_are_accepted_by_protected_save(self):
        result = self.say(self.vet, 'корова 1055 мастит препарат Мастиет форте курс 3 дня ожидание по молоку 5 дней')
        saved = fast.save(self.con, self.vet, {'scenario': result['scenario'], 'animal_id': self.cow,
                          'expected_inv': '1055', 'request_id': 'voice-0001',
                          'data': {'date': TODAY.isoformat(), 'course_days': 1, **result['fields']}})
        self.assertEqual(saved['entry']['state'], 'действует')
        self.assertEqual(self.value("""SELECT count(*) FROM audit_log WHERE entity = 'treatment' AND user_id = ?
            AND channel = 'ui'""", self.vet.id), 1)


class NegationTest(VoiceCase):
    def test_denied_action_fills_nothing(self):
        for user, text in (
                (self.vet, 'корова 1055 не выздоровела'), (self.vet, 'корова 1055 еще не выздоровела от мастита'),
                (self.vet, 'корова 1055 мастита нет'), (self.vet, 'у коровы 1055 нет мастита'),
                (self.vet, 'корова 1055 без признаков мастита'), (self.vet, 'корова 1055 мастит не подтвердился'),
                (self.vet, 'корова 1055 вакцинацию против ящура не делали'), (self.vet, 'корова 1055 лечение не закончено'),
                (self.zoo, 'корова 1055 не переводить в сухостой'), (self.zoo, 'корова 1055 переводить в сухостой не надо'),
                (self.zoo, 'корова 1055 не надо переводить в сухостой'), (self.zoo, 'корова 1055 не осеменяли'),
                (self.zoo, 'корова 1055 узи не делали'), (self.oper, 'корова 1055 не отелилась'),
                (self.oper, 'корова 1055 отела не было'), (self.oper, 'корова 1055 не доили')):
            result = self.say(user, text)
            self.assertEqual((result['scenario'], result['fields']), (None, {}), text)
            self.assertTrue(any('отрицание' in w for w in result['warnings']), (text, result['warnings']))

    def test_words_that_are_not_a_denial(self):
        for user, text, scenario in (
                (self.zoo, 'корова 1055 узи не стельная', 'pregnancy_check'),
                (self.zoo, 'корова 1055 стельность не подтвердилась', 'pregnancy_check'),
                (self.vet, 'корова 1055 мастит без ожидания', 'health'),
                (self.vet, 'корова 1055 мастит молоко не сдавать 5 дней', 'health'),
                (self.vet, 'корова 1055 мастит молоко без ограничения', 'health'),
                (self.vet, 'корова 1055 послед не отошел препарат окситоцин', 'health'),
                (self.vet, 'корова 1055 мастит комментарий температуры нет, аппетита нет', 'health'),
                (self.oper, 'корова 1055 отел легкий телочка не выжила', 'calving')):
            result = self.say(user, text)
            self.assertEqual(result['scenario'], scenario, (text, result['warnings']))

    def test_denied_result_is_not_guessed(self):
        for text in ('корова 1055 исследование на лейкоз не положительный', 'корова 1055 исследование на лейкоз не отрицательно'):
            result = self.say(self.vet, text)
            self.assertNotIn('result', result['fields'], text)
            self.assertTrue(any('отрицание' in w for w in result['warnings']), text)

    def test_several_numbers_are_not_chosen(self):
        for tail in ('ожидание по молоку пять семь дней', 'ожидание по молоку от 5 до 7 дней', 'курс 3 или 4 дня',
                     'ожидание 5-7 дней', 'молоко не сдавать 5 7 дней'):
            result = self.say(self.vet, 'корова 1055 мастит ' + tail)
            self.assertNotIn('milk_hold_days', result['fields'], tail)
            self.assertNotIn('course_days', result['fields'], tail)
            self.assertIn('milk_hold_days', result['missing'], tail)
            self.assertTrue(any('несколько чисел' in w for w in result['warnings']), tail)
        fields = self.say(self.vet, 'корова 1055 мастит курс 3 дня ожидание по молоку 5 дней')['fields']
        self.assertEqual((fields['course_days'], fields['milk_hold_days']), (3, 5))


class InterfaceTest(unittest.TestCase):
    def test_panel_is_wired_and_never_saves(self):
        page, script, entry = read('index.html'), read('voice.js'), read('fast.js')
        self.assertIn('src="voice.js"', page)
        self.assertIn('voicePanel({', entry)
        for part in ('webkitSpeechRecognition', "lang: 'ru-RU'", 'interimResults: true', 'Слушаю…', 'not-allowed',
                     'Вставить / проверить фразу', 'Сохранить в паспорт', 'abort()'):
            self.assertIn(part, script)
        self.assertEqual(script.count("api('"), 1)
        self.assertIn("api('/fast/voice'", script)  # единственный запрос — разбор, не запись
        for part in ('/fast/entries', 'requestSubmit', '.submit()', 'innerHTML'):
            self.assertNotIn(part, script)


if __name__ == '__main__':
    unittest.main()
