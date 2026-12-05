"""Перенос базы: Excel и CSV, узнавание колонок, клиенты, услуги, будущие записи, повторный перенос, права."""
import io
import json
from datetime import date, datetime, time, timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import Workbook

from bookings.models import Appointment, Service
from dashboard.models import ClientNote
from dashboard.tests import StaffTestCase
from .fields import guess_mapping, parse_datetime, parse_minutes, parse_money, parse_status, parse_time
from .models import SalonClient


def xlsx(rows, name='clients.xlsx'):
    book = Workbook()
    sheet = book.active
    for row in rows:
        sheet.append(row)
    data = io.BytesIO()
    book.save(data)
    return SimpleUploadedFile(name, data.getvalue(),
                              content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


def csv_file(text, encoding='utf-8-sig', name='clients.csv'):
    return SimpleUploadedFile(name, text.encode(encoding), content_type='text/csv')


CLIENTS = [
    ['Клиенты — выгрузка от 05.12.2026'],
    ['Имя', 'Телефон', 'Email', 'Дата рождения', 'Визиты', 'Продано', 'Последний визит', 'Комментарий'],
    ['Ирина Попеску', '+373 69 000 001', 'irina@example.com', datetime(1990, 4, 12), 12, '4 800,00', '01.11.2026',
     'Любит миндаль'],
    ['Ольга', 37369000002, '', '', 3, 900, '15.10.2026', ''],
    ['Без телефона', '', '', '', 1, 0, '', ''],
    ['Ирина повтор', '069000001', '', '', 1, 0, '', ''],
    ['Плохой номер', '12345', '', '', 0, 0, '', ''],
]


class ParseTests(StaffTestCase):
    def test_values(self):
        self.assertEqual(parse_datetime('12.10.2026 14:30'), (date(2026, 10, 12), time(14, 30)))
        self.assertEqual(parse_datetime('5 дек 2026, 10:00'), (date(2026, 12, 5), time(10)))
        self.assertEqual(parse_datetime(datetime(2026, 12, 5)), (date(2026, 12, 5), None))
        self.assertEqual(parse_time('9.30'), time(9, 30))
        self.assertEqual(parse_minutes('1 ч 30 мин'), 90)
        self.assertEqual(parse_minutes('01:15'), 75)
        self.assertEqual(parse_minutes(45), 45)
        self.assertEqual(str(parse_money('1 200,50 лей')), '1200.50')
        self.assertEqual(parse_status('Клиент не пришёл'), 'no_show')
        self.assertEqual(parse_status('Клиент пришёл'), 'completed')
        self.assertEqual(parse_status('Ожидание клиента'), 'pending')

    def test_guess_mapping_ro_and_en(self):
        mapping = guess_mapping('clients', ['Prenume', 'Telefon', 'E-mail', 'Vizite'])
        self.assertEqual((mapping['name'], mapping['phone'], mapping['email'], mapping['visits']), (0, 1, 2, 3))
        mapping = guess_mapping('services', ['Service name', 'Duration, min', 'Price'])
        self.assertEqual((mapping['name'], mapping['duration'], mapping['price']), (0, 1, 2))


class ImportTestCase(StaffTestCase):
    URL = '/api/staff/import/'

    def post(self, kind, file, **extra):
        data = {'kind': kind, 'file': file}
        for key, item in extra.items():
            data[key] = json.dumps(item) if isinstance(item, dict) else item
        return self.api.post(self.URL, data, format='multipart')


class ClientImportTests(ImportTestCase):
    def test_preview_then_commit_then_repeat(self):
        self.auth(self.owner)
        response = self.post('clients', xlsx(CLIENTS))
        self.assertEqual(response.status_code, 200, response.data)
        data = response.data
        self.assertFalse(data['committed'])
        self.assertEqual(data['headers'][0], 'Имя')  # строка с названием отчёта пропущена
        self.assertEqual(data['counts'], {'created': 2, 'duplicates': 1, 'errors': 2})
        self.assertEqual(data['sample'][0]['phone'], '+37369000001')
        self.assertFalse(SalonClient.objects.exists())

        response = self.post('clients', xlsx(CLIENTS), commit='1')
        self.assertEqual(response.status_code, 200, response.data)
        irina = SalonClient.objects.get(phone='+37369000001')
        self.assertEqual((irina.name, irina.visits, str(irina.spent), irina.birthday, irina.last_visit),
                         ('Ирина Попеску', 12, '4800.00', date(1990, 4, 12), date(2026, 11, 1)))
        self.assertEqual(ClientNote.objects.get(phone='+37369000001').text, 'Любит миндаль')

        # Повторно — обновление, без дублей
        response = self.post('clients', xlsx(CLIENTS), commit='1')
        self.assertEqual(response.data['counts']['updated'], 2)
        self.assertEqual(SalonClient.objects.count(), 2)
        self.assertEqual(ClientNote.objects.get(phone='+37369000001').text, 'Любит миндаль')

    def test_csv_cp1251_semicolon_and_manual_mapping(self):
        self.auth(self.admin)
        text = 'Клиент;Мобильный номер;Сколько раз\nАнна;069000003;5\n'
        response = self.post('clients', csv_file(text, 'cp1251'), commit='1',
                             mapping={'name': 0, 'phone': 1, 'visits': 2})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(SalonClient.objects.get().visits, 5)

    def test_missing_phone_column(self):
        self.auth(self.owner)
        response = self.post('clients', csv_file('Имя,Город\nАнна,Кишинёв\n'))
        self.assertEqual(response.data['missing'], ['Телефон'])
        self.assertEqual(self.post('clients', csv_file('Имя,Город\nАнна,Кишинёв\n'), commit='1').status_code, 400)

    def test_clients_list_and_card_merge(self):
        self.auth(self.owner)
        self.post('clients', xlsx(CLIENTS), commit='1')
        # У Ирины есть и запись у нас: визиты складываются
        self.appointment(day=self.today - timedelta(days=3), status='completed', client_phone='+37369000001',
                         client_name='Ирина П.')
        rows = self.api.get('/api/staff/clients/').data
        self.assertEqual(rows['count'], 2)
        irina = next(r for r in rows['results'] if r['phone'] == '+37369000001')
        self.assertEqual(irina['visits'], 13)
        self.assertEqual(irina['imported']['visits'], 12)
        olga = self.api.get('/api/staff/clients/card/', {'phone': '+37369000002'}).data
        self.assertEqual((olga['name'], olga['visits'], olga['appointments']), ('Ольга', 3, []))
        found = self.api.get('/api/staff/clients/', {'q': 'Ольг'}).data
        self.assertEqual([r['phone'] for r in found['results']], ['+37369000002'])
        # Удаление данных клиента — и перенесённых тоже
        self.assertEqual(self.api.post('/api/staff/clients/forget/', {'phone': '+37369000002'},
                                       format='json').status_code, 200)
        self.assertFalse(SalonClient.objects.filter(phone='+37369000002').exists())

    def test_rights_and_bad_files(self):
        self.auth(self.master_user)
        self.assertEqual(self.post('clients', xlsx(CLIENTS)).status_code, 403)
        self.auth(self.owner)
        self.assertEqual(self.post('rockets', xlsx(CLIENTS)).status_code, 400)
        bad = SimpleUploadedFile('old.xls', b'\xd0\xcf\x11\xe0', content_type='application/vnd.ms-excel')
        self.assertIn('.xlsx', self.post('clients', bad).data['error'])
        broken = SimpleUploadedFile('x.xlsx', b'PK\x03\x04broken')
        self.assertEqual(self.post('clients', broken).status_code, 400)
        # Клиенты другого салона не видны
        self.post('clients', xlsx(CLIENTS), commit='1')
        self.auth(self.owner_b)
        self.assertEqual(self.api.get('/api/staff/clients/').data['count'], 0)


class ServiceImportTests(ImportTestCase):
    def test_services(self):
        self.auth(self.owner)
        rows = [['Категория', 'Название', 'Длительность', 'Цена'],
                ['Маникюр', 'Маникюр с покрытием', '1 ч 30 мин', '350'],
                ['Маникюр', self.service.name, '60', '200'],
                ['Педикюр', 'Педикюр', '', '400 лей'],
                ['Педикюр', 'Без цены', '60', '']]
        preview = self.post('services', xlsx(rows, 'services.xlsx')).data
        self.assertEqual(preview['counts'], {'created': 2, 'exists': 1, 'errors': 1})
        self.post('services', xlsx(rows, 'services.xlsx'), commit='1')
        manicure = Service.objects.get(company=self.company, name='Маникюр с покрытием')
        self.assertEqual((manicure.duration, str(manicure.price), manicure.category.name), (90, '350.00', 'Маникюр'))
        self.assertEqual(Service.objects.get(company=self.company, name='Педикюр').duration, 60)
        self.assertIn(self.master2, manicure.masters.all())
        again = self.post('services', xlsx(rows, 'services.xlsx'), commit='1').data
        self.assertEqual(again['counts']['exists'], 3)


class AppointmentImportTests(ImportTestCase):
    def test_future_appointments(self):
        self.auth(self.owner)
        day = (self.today + timedelta(days=5)).strftime('%d.%m.%Y')
        past = (self.today - timedelta(days=5)).strftime('%d.%m.%Y')
        self.appointment(master=self.master2, day=self.today + timedelta(days=5), start=time(15), end=time(16))
        rows = [['Дата и время', 'Сотрудник', 'Услуги', 'Клиент', 'Телефон', 'Статус'],
                [f'{day} 10:00', 'Мария', self.service.name, 'Ирина', '069000001', 'Ожидание клиента'],
                [f'{day} 12:00', 'мария', 'Неизвестная услуга', 'Ольга', '069000002', ''],
                [f'{day} 15:30', 'Мария', self.service.name, 'Занято', '069000003', ''],
                [f'{day} 11:00', 'Кто-то', self.service.name, 'Анна', '069000004', ''],
                [f'{day} 13:00', 'Мария', self.service.name, 'Отмена', '069000005', 'Отменена'],
                [f'{past} 10:00', 'Мария', self.service.name, 'Прошлое', '069000006', 'Клиент пришёл']]
        preview = self.post('appointments', xlsx(rows, 'records.xlsx')).data
        self.assertEqual(preview['counts'], {'created': 2, 'errors': 2, 'cancelled': 1, 'past': 1}, preview['errors'])
        self.post('appointments', xlsx(rows, 'records.xlsx'), commit='1')
        created = Appointment.objects.filter(source='import').order_by('start_time')
        self.assertEqual([(a.client_name, a.start_time, a.master) for a in created],
                         [('Ирина', time(10), self.master2), ('Ольга', time(12), self.master2)])
        self.assertEqual(created[1].service, None)
        self.assertIn('Неизвестная услуга', created[1].notes)
        self.assertTrue(all(a.created_by_staff and a.status == 'confirmed' for a in created))
        again = self.post('appointments', xlsx(rows, 'records.xlsx'), commit='1').data
        self.assertEqual(again['counts']['exists'], 2)
        self.assertEqual(Appointment.objects.filter(source='import').count(), 2)
