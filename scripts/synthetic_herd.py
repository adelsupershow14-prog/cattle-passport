"""Вымышленное стадо для размещения в интернете: книга с теми же девятью листами, что у заказчика.

Все животные, номера, клички, люди и показатели придуманы. Данные заказчика не используются.
Генератор детерминирован: одна и та же дата даёт одну и ту же книгу. Даты привязаны к дню сборки,
чтобы на «Сегодня» были актуальные задачи.
"""
import datetime as dt
import random

from passport import importer

COWS = 170              # коров основного стада на начало истории
HISTORY_DAYS = 720
GESTATION = 280
BULLS = [('DEMO-01', 'Алтын', 'Голштинская'), ('DEMO-02', 'Буран', 'Голштинская'),
         ('DEMO-03', 'Витязь', 'Чёрно-пёстрая'), ('DEMO-04', 'Гранит', 'Голштинская')]
NAMES = ['Айка', 'Берёзка', 'Вьюга', 'Гроза', 'Дымка', 'Ежевика', 'Жемчуг', 'Заря', 'Искра', 'Клюква', 'Ласка',
         'Метель', 'Нота', 'Осока', 'Пальма', 'Роса', 'Сирень', 'Тучка', 'Умка', 'Фиалка', 'Черника', 'Юрта', 'Ягель']
VETS = ['Ветврач А.', 'Ветврач Б.']
ILLNESS = [  # диагноз, препарат, курс, ожидание по молоку, доля случаев
    ('Мастит', 'Препарат М', 3, 5, 40), ('Эндометрит', 'Препарат Э', 3, 3, 15), ('Кетоз', 'Пропиленгликоль', 5, 0, 12),
    ('Ламинит', 'Препарат Л', 3, 2, 10), ('Пододерматит', 'Препарат П', 4, 0, 10), ('Хромота', 'Препарат Х', 2, 0, 13)]
PROCEDURES = [  # мероприятие, препарат, раз в сколько дней, есть ли результат
    ('Туберкулинизация', 'Туберкулин', 182, True), ('Исследование на бруцеллёз', 'РБП', 182, True),
    ('Исследование на лейкоз', 'РИД', 365, True), ('Вакцинация против ящура', 'Вакцина Я', 182, False),
    ('Вакцинация против сибирской язвы', 'Вакцина СЯ', 365, False),
    ('Вакцинация против ИРТ, ВД, ПГ-3', 'Вакцина И', 365, False)]


class Herd:
    def __init__(self, today, seed=7):
        self.today, self.rng = today, random.Random(seed)
        self.start = today - dt.timedelta(days=HISTORY_DAYS)
        self.rows = {name: [] for name in importer.SHEETS}
        self.next_inv, self.acts = 1001, 0

    @staticmethod
    def ru(date):
        return date.strftime('%d.%m.%Y')

    def add(self, sheet, **values):
        self.rows[sheet].append([values.get(column) for column in importer.SHEETS[sheet]])

    def row(self, sheet, values):
        self.rows[sheet].append([values.get(column) for column in importer.SHEETS[sheet]])

    def new_animal(self, birth, sex, **extra):
        number = self.next_inv
        self.next_inv += 1
        return {'inv': number, 'inj': f'KZT{990000000 + number}', 'sex': sex, 'birth': birth,
                'name': self.rng.choice(NAMES) if sex == 'F' else None, 'group': None, 'gone': None, **extra}

    def days(self, low, high):
        return dt.timedelta(days=self.rng.randint(low, high))

    def move(self, animal, date, group, reason=None):
        """Перемещение продолжает цепочку: «откуда» — прежняя группа."""
        if date > self.today or (animal['gone'] and date > animal['gone']) or animal['group'] == group:
            return
        self.row('Перемещения', {'Дата': self.ru(date), 'Инв. №': animal['inv'], 'Откуда': animal['group'],
                                 'Куда': group, 'Основание': reason})
        animal['group'] = group

    def dispose(self, animal, date, kind, reason):
        self.acts += 1
        animal['gone'], animal['status'] = date, 'выбыл'
        self.row('Выбытие', {'Дата': self.ru(date), 'ИНЖ': animal['inj'], 'Инв. №': animal['inv'], 'Вид выбытия': kind,
                             'Причина': reason, 'Живой вес, кг': None if kind == 'гибель' else self.rng.randint(60, 620),
                             'Акт №': f'Д-{self.acts:04}'})

    def register(self, animal):
        self.row('Реестр', {
            'Инв. №': animal['inv'], 'ИНЖ': animal['inj'], 'Кличка': animal['name'],
            'Пол': 'тёлка' if animal['sex'] == 'F' else 'бычок', 'Порода': animal.get('breed', 'Голштинская'),
            'Дата рождения': self.ru(animal['birth']), 'Мать': animal.get('dam'), 'Отец': animal.get('sire'),
            'Происхождение': animal['origin'],
            'Дата поступления': self.ru(animal['arrival']) if animal.get('arrival') else None,
            'Группа': None if animal['gone'] else animal['group'], 'Статус': 'выбыл' if animal['gone'] else 'в стаде'})
        self.procedures(animal)

    def procedures(self, animal):
        for number, (kind, product, every, examined) in enumerate(PROCEDURES):
            # первое мероприятие — по плану хозяйства, а молодняку — когда подойдёт возраст
            date = max(self.start + dt.timedelta(days=20 + number * 17), animal['birth'] + dt.timedelta(days=185))
            while date <= (animal['gone'] or self.today):
                result = None
                if examined:
                    positive = kind.endswith('лейкоз') and animal['inv'] % 47 == 0
                    result = 'пол.' if positive else 'отр.'
                    if not positive and animal['inv'] % 19 == 0 and kind.endswith('бруцеллёз'):
                        result = '-'  # результат не определён
                self.row('Ветмероприятия', {'Дата': self.ru(date), 'ИНЖ': animal['inj'], 'Мероприятие': kind,
                                            'Препарат / метод': product, 'Серия': f'S{date:%y%m}', 'Результат': result})
                date += dt.timedelta(days=every)

    def insemination(self, cow, date, result, until):
        """Записать осеменение (если оно было до даты until) и вернуть код быка."""
        bull = self.rng.choice(BULLS)[0]
        if date >= until:
            return bull
        check = date + self.days(32, 40)
        known = check < until
        self.row('Осеменения', {
            'Дата': self.ru(date), 'Инв. №': cow['inv'], 'Бык': bull, 'Техник': 'Техник В.',
            'Как выявили готовность': self.rng.choice(['наблюдение', 'синхронизация']),
            'Дата УЗИ': self.ru(check) if known else None, 'Результат УЗИ': result if known else None})
        return bull

    def cycle(self, cow, until):
        """Отёлы и осеменения одной коровы за всю историю; until — дата, после которой записей о ней нет."""
        calvings = []
        calving = self.start - self.days(0, 330)
        lactation = 1
        sire = self.insemination(cow, calving - self.days(GESTATION - 3, GESTATION + 3), 'стельная', until)
        while calving <= self.today:
            calvings.append((calving, lactation, sire))
            first = calving + self.days(60, 95)
            pregnant_at = first if self.rng.random() < 0.65 else first + self.days(28, 50)
            for date in sorted({first, pregnant_at}):
                bull = self.insemination(cow, date, 'стельная' if date == pregnant_at else 'яловая', until)
                if date == pregnant_at:
                    sire = bull  # отец следующего телёнка — бык плодотворного осеменения
            calving = pregnant_at + self.days(GESTATION - 3, GESTATION + 3)
            lactation += 1
        return calvings, calving  # прошедшие отёлы и дата следующего (в будущем)

    def calf(self, cow, date):
        sex = self.rng.choice('FM')
        calf = self.new_animal(date, sex, origin='собственного воспроизводства', dam=cow['inv'], sire=cow['calf_sire'])
        self.row('Отёлы', {'Дата отёла': self.ru(date), 'Инв. № коровы': cow['inv'], '№ лактации': cow['lactation'],
                           'Ход отёла': self.rng.choices(['лёгкий', 'с помощью', 'тяжёлый'], [82, 13, 5])[0],
                           'Пол телёнка': 'т' if sex == 'F' else 'б', 'Вес телёнка, кг': self.rng.randint(30, 44),
                           'Инв. № телёнка': calf['inv']})
        self.move(calf, date, 'Профилакторий', 'рождение')
        if sex == 'M' and date + dt.timedelta(days=40) <= self.today:
            self.dispose(calf, date + self.days(20, 40), 'продажа', 'реализация бычков на откорм')
        else:
            for age, group in ((21, 'Телята до 3 мес'), (92, 'Телки 3-6 мес'), (183, 'Телки 6-12 мес'),
                               (366, 'Телки случного возраста')):
                self.move(calf, date + dt.timedelta(days=age), group, 'перевод по возрасту')
        self.register(calf)

    def milk(self, cow, calvings, following):
        """Контрольные дойки 15-го числа: от пятого дня лактации до запуска."""
        month = self.start.replace(day=15)
        high_cells = self.rng.random() < 0.22
        base = self.rng.uniform(0.82, 1.18)
        while month <= (cow['gone'] or self.today):
            past = [c for c in calvings if c <= month]
            if past:
                last = max(past)
                upcoming = min([c for c in calvings if c > month] + [following])
                days = (month - last).days
                if days >= 5 and month < upcoming - dt.timedelta(days=60):
                    curve = 24 + 16 * min(days / 60, 1) - max(days - 90, 0) * 0.055
                    season = 1.0 - 0.05 * (month.month in (3, 4, 5))
                    kg = max(8.0, curve * base * season + self.rng.gauss(0, 1.8))
                    cells = self.rng.randint(260, 1400) if high_cells and self.rng.random() < 0.75 \
                        else self.rng.randint(50, 230)
                    no_lab = self.rng.random() < 0.015  # проба не попала в лабораторию
                    self.row('Контрольные дойки', {
                        'Animal ID': cow['inv'], 'Test date': month.isoformat(), 'Milk (kg)': round(kg, 1),
                        'Fat (%)': None if no_lab else round(self.rng.gauss(3.75, 0.15), 2),
                        'Protein (%)': None if no_lab else round(self.rng.gauss(3.22, 0.08), 2),
                        'SCC (x1000/ml)': None if no_lab else cells, 'DIM': days})
            month = (month + dt.timedelta(days=32)).replace(day=15)

    def sickness(self, cow, recent):
        weights = [item[4] for item in ILLNESS]
        dates = [self.start + self.days(0, HISTORY_DAYS - 20) for _ in range(self.rng.choices([0, 1, 2, 3], [45, 33, 16, 6])[0])]
        if recent:
            dates.append(self.today - self.days(0, 4))
        for date in sorted(set(dates)):
            if cow['gone'] and date > cow['gone']:
                continue
            diagnosis, drug, course, hold, _ = ILLNESS[0] if recent and date == max(dates) \
                else self.rng.choices(ILLNESS, weights)[0]
            self.row('Ветжурнал', {'Дата': self.ru(date), 'Животное': cow['inv'], 'Диагноз': diagnosis, 'Препарат': drug,
                                   'Доза': 'по инструкции', 'Способ введения': 'в/м', 'Курс, дн.': course,
                                   'Ожидание по молоку, дн.': hold, 'Ветврач': self.rng.choice(VETS)})

    def cow(self, index):
        birth = self.start - self.days(1100, 2300)
        arrival = birth + self.days(500, 700)
        cow = self.new_animal(birth, 'F', origin=self.rng.choice(['покупка KZ', 'импорт DE']), arrival=arrival)
        # часть коров выбывает во второй половине истории
        if index % 11 == 3:
            kind, reason = self.rng.choice([
                ('выбраковка (продажа)', 'хронический мастит'), ('вынужденная выбраковка', 'болезни конечностей'),
                ('выбраковка (продажа)', 'низкая продуктивность'), ('выбраковка (продажа)', 'яловость'),
                ('гибель', 'травма')])
            leaving = self.today - self.days(1, 330)
        else:
            leaving = None
        calvings, following = self.cycle(cow, until=leaving or self.today)
        self.move(cow, arrival, 'Дойное 1', 'поступление')
        if leaving:
            cow['gone'] = leaving
        events = []
        for date, lactation, sire in calvings:
            events += [(date - dt.timedelta(days=60), 'Сухостой', None), (date - dt.timedelta(days=6), 'Родильное', None),
                       (date, 'Новотельные', (lactation, sire)), (date + dt.timedelta(days=21), 'Раздой', None),
                       (date + dt.timedelta(days=110), self.rng.choice(['Дойное 1', 'Дойное 2']), None)]
        events += [(following - dt.timedelta(days=60), 'Сухостой', None), (following - dt.timedelta(days=6), 'Родильное', None)]
        for date, group, calved in sorted(events, key=lambda e: e[0]):
            if date <= arrival or date > (leaving or self.today):
                continue
            if calved:
                cow['lactation'], cow['calf_sire'] = calved
                self.calf(cow, date)
            if date >= self.start - dt.timedelta(days=340):
                self.move(cow, date, group)
        dated = [d for d, *_ in calvings if not leaving or d <= leaving]
        self.milk(cow, dated, following)
        self.sickness(cow, recent=index % 29 == 5 and not leaving)
        if leaving:
            cow['gone'] = None
            self.dispose(cow, leaving, kind, reason)
        self.register(cow)

    def build(self):
        for code, name, breed in BULLS:
            self.row('Быки', {'Код': code, 'Кличка': name, 'Порода': breed, 'Поставщик': 'Племцентр (вымышленный)',
                              'Страна': 'KZ'})
        for index in range(COWS):
            self.cow(index)
        # несколько строк, которые приложение обязано отложить: так на демо виден карантин
        for offset in (3, 9):
            self.row('Ветжурнал', {'Дата': self.ru(self.today - dt.timedelta(days=offset)), 'Животное': 'Заря',
                                   'Диагноз': 'Мастит', 'Препарат': 'Препарат М', 'Курс, дн.': 3,
                                   'Ожидание по молоку, дн.': 5})
        self.row('Контрольные дойки', {'Animal ID': 999999, 'Test date': self.today.isoformat(), 'Milk (kg)': 25})
        return {name: [list(importer.SHEETS[name]), *rows] for name, rows in self.rows.items()}


def sheets(today=None):
    """{лист: [заголовки, строки…]} — формат для scripts.make_demo_file.write_xlsx."""
    return Herd(today or dt.date.today()).build()
