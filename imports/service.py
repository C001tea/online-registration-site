"""Разбор строк и перенос: клиенты, услуги, будущие записи.

Одна функция и для просмотра (commit=False — ничего не пишет, считает что будет), и для переноса.
Повторный перенос того же файла безопасен: клиенты обновляются, существующие услуги и записи пропускаются.
"""
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from bookings.models import Appointment, Master, Service, ServiceCategory
from bookings.phone import normalize_phone
from bookings.slots import ACTIVE_STATUSES
from dashboard.models import ClientNote
from dashboard.serializers import PHONE_REGION
from .fields import (FIELDS, find_header, guess_mapping, norm, parse_date, parse_datetime, parse_int,
                     parse_minutes, parse_money, parse_status, parse_time)
from .models import SalonClient
from .table import cell_text

SAMPLE_ROWS = 8
MAX_ERRORS = 50
DEFAULT_DURATION = 60
SOURCE = 'import'


class Result:
    def __init__(self):
        self.counts = Counter()
        self.errors = []
        self.sample = []

    def error(self, line, message):
        self.counts['errors'] += 1
        if len(self.errors) < MAX_ERRORS:
            self.errors.append({'row': line, 'message': message})

    def data(self):
        return {'counts': dict(self.counts), 'errors': self.errors, 'sample': self.sample}


def value(row, mapping, key):
    index = mapping.get(key)
    if index is None or index >= len(row):
        return None
    return row[index]


def text(row, mapping, key, limit=200):
    return cell_text(value(row, mapping, key))[:limit]


def phone_of(raw):
    raw = cell_text(raw)
    if not raw:
        return None
    # В выгрузках номер бывает числом без «+»: 37369123456 или 69123456
    digits = ''.join(ch for ch in raw if ch.isdigit() or ch == '+')
    for candidate in (raw, digits, '+' + digits.lstrip('+')):
        phone = normalize_phone(candidate, PHONE_REGION)
        if phone:
            return phone
    return None


def prepare(kind, rows, mapping=None):
    """-> (заголовки, строки данных с номерами строк файла, mapping)."""
    header_index = find_header(kind, rows)
    headers = [cell_text(h) for h in rows[header_index]]
    if mapping is None:
        mapping = guess_mapping(kind, headers)
    data = [(header_index + offset + 2, row) for offset, row in enumerate(rows[header_index + 1:])]
    return headers, data, mapping


def missing_required(kind, mapping):
    labels = []
    for key, label, required, _ in FIELDS[kind]:
        if required and mapping.get(key) is None:
            labels.append(label)
    return labels


# --- клиенты ---

def import_clients(company, data, mapping, commit):
    result = Result()
    seen = set()
    existing = {c.phone: c for c in SalonClient.objects.filter(company=company)}
    for line, row in data:
        phone = phone_of(value(row, mapping, 'phone'))
        name = ' '.join(filter(None, [text(row, mapping, 'name'), text(row, mapping, 'surname')]))[:200]
        if not phone:
            if cell_text(value(row, mapping, 'phone')) or name:
                result.error(line, f'Нет телефона или неверный номер{": " + name if name else ""}')
            continue
        if phone in seen:
            result.counts['duplicates'] += 1
            continue
        seen.add(phone)
        item = {
            'phone': phone, 'name': name,
            'email': text(row, mapping, 'email', 254) if '@' in text(row, mapping, 'email', 254) else '',
            'birthday': parse_date(value(row, mapping, 'birthday')),
            'visits': parse_int(value(row, mapping, 'visits')) or 0,
            'spent': parse_money(value(row, mapping, 'spent')) or Decimal('0'),
            'first_visit': parse_date(value(row, mapping, 'first_visit')),
            'last_visit': parse_date(value(row, mapping, 'last_visit')),
        }
        note = cell_text(value(row, mapping, 'note'))[:2000]
        result.counts['updated' if phone in existing else 'created'] += 1
        if len(result.sample) < SAMPLE_ROWS:
            result.sample.append({**item, 'note': note, 'spent': str(item['spent']),
                                  **{k: item[k].isoformat() if item[k] else None
                                     for k in ('birthday', 'first_visit', 'last_visit')}})
        if not commit:
            continue
        client = existing.get(phone) or SalonClient(company=company, phone=phone, source=SOURCE)
        for field, field_value in item.items():
            # Пустое в файле не стирает то, что уже есть
            if field_value not in (None, '', 0, Decimal('0')) or client.pk is None:
                setattr(client, field, field_value)
        client.save()
        if note:
            saved = ClientNote.objects.filter(company=company, phone=phone).first()
            if saved is None:
                ClientNote.objects.create(company=company, phone=phone, text=note)
            elif note not in saved.text:
                saved.text = f'{saved.text}\n{note}'.strip()
                saved.save(update_fields=['text', 'updated_at'])
    return result


# --- услуги ---

def import_services(company, data, mapping, commit, assign_all=True):
    result = Result()
    existing = {norm(s.name) for s in Service.objects.filter(company=company)}
    categories = {norm(c.name): c for c in ServiceCategory.objects.filter(company=company)}
    masters = list(company.masters.filter(is_active=True)) if assign_all else []
    seen = set()
    for line, row in data:
        name = text(row, mapping, 'name')
        if not name:
            continue
        key = norm(name)
        if key in existing:
            result.counts['exists'] += 1
            continue
        if key in seen:
            result.counts['duplicates'] += 1
            continue
        price = parse_money(value(row, mapping, 'price'))
        if price is None or price < 0:
            result.error(line, f'Нет цены: {name}')
            continue
        duration = parse_minutes(value(row, mapping, 'duration'))
        if duration is not None and not 5 <= duration <= 720:
            result.error(line, f'Странная длительность ({duration} мин): {name}')
            continue
        seen.add(key)
        category_name = text(row, mapping, 'category')
        result.counts['created'] += 1
        if len(result.sample) < SAMPLE_ROWS:
            result.sample.append({'name': name, 'category': category_name, 'price': str(price),
                                  'duration': duration or DEFAULT_DURATION})
        if not commit:
            continue
        category = None
        if category_name:
            category = categories.get(norm(category_name))
            if category is None:
                category = categories[norm(category_name)] = ServiceCategory.objects.create(
                    company=company, name=category_name)
        service = Service.objects.create(company=company, category=category, name=name,
                                         duration=duration or DEFAULT_DURATION, price=price)
        if masters:
            service.masters.add(*masters)
    return result


# --- будущие записи ---

def master_index(company):
    """Имя мастера в файле -> мастер: полное имя, без регистра; при единственном совпадении — по первому слову."""
    masters = list(company.masters.all())
    full = {norm(m.name): m for m in masters}
    first = Counter(norm(m.name).split(' ')[0] for m in masters if m.name)
    by_first = {norm(m.name).split(' ')[0]: m for m in masters if m.name and first[norm(m.name).split(' ')[0]] == 1}

    def find(name):
        key = norm(name)
        if not key:
            return None
        return full.get(key) or by_first.get(key.split(' ')[0])
    return find


def import_appointments(company, data, mapping, commit):
    result = Result()
    find_master = master_index(company)
    services = {norm(s.name): s for s in Service.objects.filter(company=company)}
    today = timezone.localdate()
    for line, row in data:
        day, clock = parse_datetime(value(row, mapping, 'date'))
        clock = parse_time(value(row, mapping, 'time')) or clock
        master_name = text(row, mapping, 'master')
        if not day and not master_name:
            continue
        if not day or not clock:
            result.error(line, 'Не понятны дата или время')
            continue
        if day < today:
            # Прошлые визиты переносятся статистикой из файла клиентов
            result.counts['past'] += 1
            continue
        status = parse_status(value(row, mapping, 'status'))
        if status in ('cancelled', 'no_show'):
            result.counts['cancelled'] += 1
            continue
        master = find_master(master_name)
        if master is None:
            result.error(line, f'Мастер «{master_name or "—"}» не найден — добавьте его в «Мастера» с тем же именем')
            continue
        service_name = text(row, mapping, 'service')
        # В выгрузке может быть несколько услуг через запятую — берём первую известную
        service = services.get(norm(service_name)) or next(
            (services[norm(part)] for part in service_name.split(',') if norm(part) in services), None)
        duration = parse_minutes(value(row, mapping, 'duration')) or (service.duration if service else DEFAULT_DURATION)
        phone = phone_of(value(row, mapping, 'phone')) or ''
        client = text(row, mapping, 'client') or 'Клиент'
        start = datetime.combine(day, clock)
        end = start + timedelta(minutes=duration)
        if end.date() != day:
            result.error(line, 'Запись заканчивается после полуночи')
            continue
        busy = Appointment.objects.filter(master=master, date=day, status__in=ACTIVE_STATUSES,
                                          start_time__lt=end.time(), end_time__gt=clock)
        if busy.filter(client_phone=phone, start_time=clock).exists():
            result.counts['exists'] += 1
            continue
        if busy.exists():
            result.error(line, f'{day:%d.%m} {clock:%H:%M} у мастера {master.name} уже есть запись')
            continue
        price = parse_money(value(row, mapping, 'price'))
        result.counts['created'] += 1
        if len(result.sample) < SAMPLE_ROWS:
            result.sample.append({'date': day.isoformat(), 'time': clock.strftime('%H:%M'), 'master': master.name,
                                  'service': service.name if service else service_name, 'client': client,
                                  'phone': phone, 'duration': duration})
        if not commit:
            continue
        notes = cell_text(value(row, mapping, 'note'))[:1000]
        if service is None and service_name:
            notes = f'Услуга: {service_name}\n{notes}'.strip()
        Appointment.objects.create(
            company=company, master=master, service=service, client_name=client[:200], client_phone=phone,
            date=day, start_time=clock, end_time=end.time(), status='confirmed',
            price=price if price is not None else (service.price if service else None),
            notes=notes, created_by_staff=True, source=SOURCE,
        )
    return result


def run(kind, company, rows, mapping=None, commit=False, **options):
    headers, data, mapping = prepare(kind, rows, mapping)
    missing = missing_required(kind, mapping)
    payload = {
        'kind': kind,
        'headers': headers,
        'mapping': mapping,
        'fields': [{'key': key, 'label': label, 'required': required} for key, label, required, _ in FIELDS[kind]],
        'rows': len(data),
        'missing': missing,
    }
    if missing:
        return {**payload, 'counts': {}, 'errors': [], 'sample': []}
    handler = {'clients': import_clients, 'services': import_services, 'appointments': import_appointments}[kind]
    if commit:
        with transaction.atomic():
            result = handler(company, data, mapping, True, **options)
    else:
        result = handler(company, data, mapping, False, **options)
    return {**payload, **result.data()}
