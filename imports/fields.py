"""Что переносим и как узнать колонку по заголовку (Altegio, YCLIENTS, свои таблицы; RU / RO / EN)."""
import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from .table import cell_text

# kind -> [(поле, подпись, обязательное, синонимы заголовка)]
FIELDS = {
    'clients': [
        ('name', 'Имя', False, ['имя', 'фио', 'клиент', 'имя клиента', 'name', 'full name', 'nume', 'prenume',
                                'nume complet', 'client', 'first name']),
        ('surname', 'Фамилия', False, ['фамилия', 'surname', 'last name', 'nume de familie']),
        ('phone', 'Телефон', True, ['телефон', 'тел', 'номер телефона', 'мобильный', 'телефон клиента', 'phone',
                                    'mobile', 'telefon', 'nr telefon', 'număr de telefon', 'numar de telefon']),
        ('email', 'Email', False, ['email', 'e-mail', 'почта', 'электронная почта', 'e mail']),
        ('birthday', 'Дата рождения', False, ['дата рождения', 'день рождения', 'birthday', 'birth date',
                                              'date of birth', 'data nașterii', 'data nasterii']),
        ('note', 'Комментарий', False, ['комментарий', 'заметка', 'примечание', 'комментарий к клиенту', 'comment',
                                        'note', 'notes', 'comentariu', 'notă', 'nota']),
        ('visits', 'Визиты', False, ['визиты', 'визитов', 'количество визитов', 'кол-во визитов', 'посещения',
                                     'visits', 'vizite', 'număr vizite']),
        ('spent', 'Сумма покупок', False, ['продано', 'потрачено', 'сумма', 'сумма покупок', 'оплачено', 'выручка',
                                           'spent', 'sold', 'total', 'paid', 'sumă', 'suma', 'vândut']),
        ('first_visit', 'Первый визит', False, ['первый визит', 'дата первого визита', 'first visit',
                                                'prima vizită', 'prima vizita']),
        ('last_visit', 'Последний визит', False, ['последний визит', 'дата последнего визита', 'last visit',
                                                  'ultima vizită', 'ultima vizita']),
    ],
    'services': [
        ('name', 'Название услуги', True, ['название', 'услуга', 'наименование', 'название услуги', 'service',
                                           'name', 'serviciu', 'denumire', 'denumirea serviciului']),
        ('category', 'Категория', False, ['категория', 'группа', 'категория услуг', 'category', 'categorie',
                                          'grupa']),
        ('duration', 'Длительность', False, ['длительность', 'продолжительность', 'время', 'минут', 'мин',
                                             'длительность, мин', 'duration', 'durata', 'durată', 'minute']),
        ('price', 'Цена', True, ['цена', 'стоимость', 'цена от', 'базовая цена', 'price', 'cost', 'preț', 'pret']),
    ],
    'appointments': [
        ('date', 'Дата', True, ['дата', 'дата визита', 'дата записи', 'дата и время', 'дата и время визита',
                                'date', 'data', 'data vizitei']),
        ('time', 'Время', False, ['время', 'время визита', 'начало', 'время начала', 'time', 'start', 'ora',
                                  'ora începerii']),
        ('master', 'Мастер', True, ['сотрудник', 'мастер', 'специалист', 'исполнитель', 'staff', 'master',
                                    'specialist', 'employee', 'angajat', 'maestru']),
        ('service', 'Услуга', False, ['услуга', 'услуги', 'service', 'services', 'serviciu', 'servicii']),
        ('client', 'Клиент', False, ['клиент', 'имя клиента', 'имя', 'фио', 'client', 'name', 'nume']),
        ('phone', 'Телефон', False, ['телефон', 'телефон клиента', 'тел', 'phone', 'telefon']),
        ('duration', 'Длительность', False, ['длительность', 'продолжительность', 'duration', 'durata']),
        ('price', 'Стоимость', False, ['стоимость', 'цена', 'сумма', 'price', 'cost', 'preț', 'pret', 'suma']),
        ('status', 'Статус', False, ['статус', 'статус записи', 'status', 'stare']),
        ('note', 'Комментарий', False, ['комментарий', 'комментарий к записи', 'примечание', 'comment', 'note',
                                        'comentariu']),
    ],
}
KINDS = tuple(FIELDS)


def norm(text):
    text = cell_text(text).lower().replace('ё', 'е')
    text = re.sub(r'[\s_]+', ' ', text)
    return text.strip(' :*.')


def guess_mapping(kind, headers):
    """{поле: номер колонки или None} — сначала точные совпадения заголовка, потом «содержит»."""
    names = [norm(h) for h in headers]
    mapping = {key: None for key, *_ in FIELDS[kind]}
    used = set()
    for exact in (True, False):
        for key, _, _, synonyms in FIELDS[kind]:
            if mapping[key] is not None:
                continue
            for index, name in enumerate(names):
                if index in used or not name:
                    continue
                if any(name == s if exact else (len(s) > 3 and s in name) for s in synonyms):
                    mapping[key] = index
                    used.add(index)
                    break
    return mapping


def find_header(kind, rows, scan=15):
    """Номер строки заголовков: та, где узнаётся больше всего колонок (над ней бывает название отчёта)."""
    best, best_score = 0, -1
    for index, row in enumerate(rows[:scan]):
        score = sum(1 for v in guess_mapping(kind, row).values() if v is not None)
        if score > best_score:
            best, best_score = index, score
    return best


# --- значения ---

DATE_FORMATS = ('%d.%m.%Y', '%d.%m.%y', '%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%Y.%m.%d', '%d.%m.%Y %H:%M',
                '%d.%m.%Y %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d %H:%M:%S', '%d/%m/%Y %H:%M', '%Y-%m-%dT%H:%M:%S')
MONTHS = {'янв': 1, 'фев': 2, 'мар': 3, 'апр': 4, 'мая': 5, 'май': 5, 'июн': 6, 'июл': 7, 'авг': 8, 'сен': 9,
          'окт': 10, 'ноя': 11, 'дек': 12}


def parse_datetime(value):
    """-> (date | None, time | None) из даты, даты со временем или текста «12.10.2026 14:30» / «12 окт 2026»."""
    if isinstance(value, datetime):
        return value.date(), (value.time() if (value.hour or value.minute) else None)
    if isinstance(value, date):
        return value, None
    if isinstance(value, (int, float)) and 20000 < value < 80000:
        # Excel хранит дату числом дней с 30.12.1899
        moment = datetime(1899, 12, 30) + timedelta(days=float(value))
        return moment.date(), (moment.time().replace(microsecond=0) if moment.hour or moment.minute else None)
    text = cell_text(value)
    if not text:
        return None, None
    for fmt in DATE_FORMATS:
        try:
            moment = datetime.strptime(text, fmt)
            return moment.date(), (moment.time() if '%H' in fmt else None)
        except ValueError:
            continue
    match = re.match(r'(\d{1,2})\s+([а-яё]{3})[а-яё]*\.?\s+(\d{4})(?:\D+(\d{1,2}):(\d{2}))?', text.lower())
    if match and match.group(2)[:3] in MONTHS:
        try:
            day = date(int(match.group(3)), MONTHS[match.group(2)[:3]], int(match.group(1)))
        except ValueError:
            return None, None
        clock = time(int(match.group(4)), int(match.group(5))) if match.group(4) else None
        return day, clock
    return None, None


def parse_date(value):
    return parse_datetime(value)[0]


def parse_time(value):
    if isinstance(value, time):
        return value.replace(second=0, microsecond=0)
    if isinstance(value, datetime):
        return value.time().replace(second=0, microsecond=0)
    if isinstance(value, float) and 0 <= value < 1:
        minutes = round(value * 24 * 60)
        return time(minutes // 60, minutes % 60)
    match = re.search(r'(\d{1,2})[:.](\d{2})', cell_text(value))
    if match and int(match.group(1)) < 24 and int(match.group(2)) < 60:
        return time(int(match.group(1)), int(match.group(2)))
    return None


def parse_money(value):
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value)).quantize(Decimal('0.01'))
    text = cell_text(value).replace('\xa0', '').replace(' ', '')
    match = re.search(r'-?\d+(?:[.,]\d+)?', text)
    if not match:
        return None
    try:
        return Decimal(match.group(0).replace(',', '.')).quantize(Decimal('0.01'))
    except InvalidOperation:
        return None


def parse_minutes(value):
    """«90», «1:30», «1 ч 30 мин», «1h 30m», время 01:30 из Excel -> 90."""
    if isinstance(value, time):
        return value.hour * 60 + value.minute or None
    if isinstance(value, (int, float)):
        if 0 < value < 1:
            return round(value * 24 * 60) or None
        return int(value) or None
    text = cell_text(value).lower()
    match = re.match(r'^(\d{1,2}):(\d{2})', text)
    if match:
        return int(match.group(1)) * 60 + int(match.group(2)) or None
    hours = re.search(r'(\d+)\s*(?:ч|час|h|ore|ora)', text)
    minutes = re.search(r'(\d+)\s*(?:м|мин|m|min)', text)
    if hours or minutes:
        return (int(hours.group(1)) * 60 if hours else 0) + (int(minutes.group(1)) if minutes else 0) or None
    match = re.search(r'\d+', text)
    return int(match.group(0)) if match and int(match.group(0)) else None


def parse_int(value):
    if isinstance(value, (int, float)):
        return max(0, int(value))
    match = re.search(r'\d+', cell_text(value).replace(' ', ''))
    return int(match.group(0)) if match else None


STATUS_WORDS = [
    ('cancelled', ['отмен', 'удал', 'cancel', 'anulat']),
    ('no_show', ['не приш', 'неявк', 'no show', 'no-show', 'nu a venit']),
    ('completed', ['приш', 'выполн', 'заверш', 'оплач', 'arrived', 'completed', 'done', 'finaliz', 'a venit']),
    ('pending', ['ожида', 'не подтвер', 'pending', 'în așteptare']),
    ('confirmed', ['подтвер', 'confirm', 'confirmat']),
]


def parse_status(value):
    text = norm(value)
    for status, words in STATUS_WORDS:
        if any(word in text for word in words):
            return status
    return None
