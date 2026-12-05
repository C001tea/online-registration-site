"""Клиентская база салона: клиенты — номера телефонов из записей этого салона."""
import re
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Count, F, Max, Min, OuterRef, Q, Subquery, Sum
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from bookings.models import Appointment
from bookings.terms import price_of
from bookings.phone import normalize_phone
from bookings.slots import ACTIVE_STATUSES
from .errors import StaffError
from finance import penalties
from finance.models import METHOD_CHOICES, CashOperation, Penalty
from feedback.models import VisitReview
from imports.models import SalonClient
from notifications.models import AppointmentTelegram
from portfolio.models import WorkPhoto
from retention.models import RhythmMessage
from .models import ClientNote
from .permissions import NOT_ENOUGH_RIGHTS_MESSAGE, IsStaffManager, IsStaffManagerOrIndependent
from .serializers import PHONE_REGION

PAGE_SIZE = 50
MAX_HISTORY = 200
SORTS = {
    'last': ('-last_date', 'client_phone'),
    'visits': ('-visits', '-last_date', 'client_phone'),
    # Без оплат (NULL) — в конце: в Postgres NULL при DESC идёт первым
    'paid': (F('paid_sum').desc(nulls_last=True), '-last_date', 'client_phone'),
    'name': ('name', 'client_phone'),
}
NOT_FOUND_MESSAGE = 'Клиент не найден'
FORGOTTEN_NAME = 'Клиент (данные удалены)'


def money(value):
    return str((value or Decimal('0')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def scope(request):
    """Записи, которые видит сотрудник: владелец и админ — весь салон, мастер (работает сам) — только свои."""
    staff = request.staff
    filters = {'company': staff.company}
    if not staff.is_manager:
        filters['master'] = staff.master
    return filters


def client_rows(company, master=None, **filters):
    """Записи салона (или одного мастера), сгруппированные по телефону, со статистикой."""
    today = timezone.localdate()
    own = {'master': master} if master is not None else {}
    appointments = Appointment.objects.filter(company=company, **own, **filters).exclude(client_phone='')
    latest_name = (Appointment.objects.filter(company=company, client_phone=OuterRef('client_phone'), **own)
                   .order_by('-date', '-start_time', '-id').values('client_name')[:1])
    return appointments.values('client_phone').annotate(
        name=Subquery(latest_name),
        total=Count('id'),
        visits=Count('id', filter=Q(status='completed')),
        no_shows=Count('id', filter=Q(status='no_show')),
        cancelled=Count('id', filter=Q(status='cancelled')),
        paid_sum=Sum('payment__amount'),
        paid_count=Count('payment'),
        first_date=Min('date'),
        last_date=Max('date'),
        last_visit=Max('date', filter=Q(status='completed')),
        next_visit=Min('date', filter=Q(status__in=ACTIVE_STATUSES, date__gte=today)),
    )


def imported_data(client):
    if client is None:
        return None
    return {'visits': client.visits, 'spent': money(client.spent),
            'first_visit': client.first_visit.isoformat() if client.first_visit else None,
            'last_visit': client.last_visit.isoformat() if client.last_visit else None,
            'birthday': client.birthday.isoformat() if client.birthday else None, 'email': client.email}


def merge_imported(data, client):
    """Визиты, сумма и даты из старой программы (Altegio, Excel) — вместе с визитами у нас."""
    if client is None:
        return data
    data['visits'] += client.visits
    data['paid'] = money(Decimal(data['paid']) + client.spent)
    dates = [d for d in (data['last_visit'], client.last_visit and client.last_visit.isoformat()) if d]
    data['last_visit'] = max(dates) if dates else None
    firsts = [d for d in (data['first_date'], client.first_visit and client.first_visit.isoformat()) if d]
    data['first_date'] = min(firsts) if firsts else None
    if not data['name']:
        data['name'] = client.name
    data['imported'] = imported_data(client)
    return data


def imported_only_row(client):
    return {'client_phone': client.phone, 'name': client.name, 'total': 0, 'visits': 0, 'no_shows': 0,
            'cancelled': 0, 'paid_sum': None, 'paid_count': 0, 'first_date': None, 'last_date': None,
            'last_visit': None, 'next_visit': None}


def row_data(row):
    paid_count = row['paid_count']
    return {
        'phone': row['client_phone'],
        'name': row['name'] or '',
        'total': row['total'],
        'visits': row['visits'],
        'no_shows': row['no_shows'],
        'cancelled': row['cancelled'],
        'paid': money(row['paid_sum']),
        'average_check': money(row['paid_sum'] / paid_count) if paid_count else None,
        'first_date': row['first_date'].isoformat() if row['first_date'] else None,
        'last_visit': row['last_visit'].isoformat() if row['last_visit'] else None,
        'next_visit': row['next_visit'].isoformat() if row['next_visit'] else None,
    }


def phone_param(value):
    phone = normalize_phone((value or '').strip(), PHONE_REGION)
    if not phone:
        raise StaffError('Неверный номер телефона')
    return phone


class ClientListView(APIView):
    """GET ?q=имя или цифры телефона&sort=last|visits|paid|name&page=1 -> {count, page_size, results}

    Мастер, который работает сам, видит только своих клиентов и только их визиты к нему.
    """
    permission_classes = [IsStaffManagerOrIndependent]

    def get(self, request):
        company = request.staff.company
        visible = scope(request)
        rows = client_rows(company, visible.get('master'))
        query = (request.query_params.get('q') or '').strip()
        if query:
            # Номер ищем без ведущего 0: «069…» хранится как «+37369…»
            digits = re.sub(r'\D', '', query).lstrip('0')
            match = Q(client_name__icontains=query)
            if len(digits) >= 3:
                match |= Q(client_phone__contains=digits)
            phones = Appointment.objects.filter(**visible).filter(match).values('client_phone')
            rows = rows.filter(client_phone__in=phones)
        if request.query_params.get('blacklist') == '1':
            rows = rows.filter(client_phone__in=Penalty.objects.filter(
                company=company, status__in=penalties.ACTIVE).values('phone'))
        try:
            page = max(1, int(request.query_params.get('page') or 1))
        except ValueError:
            page = 1
        start = (page - 1) * PAGE_SIZE
        sort = request.query_params.get('sort')
        if request.staff.is_manager and SalonClient.objects.filter(company=company).exists():
            return self.with_imported(request, company, rows, query, sort, start)
        rows = rows.order_by(*SORTS.get(sort, SORTS['last']))
        page_rows = list(rows[start:start + PAGE_SIZE])
        black = penalties.blacklist(company, [row['client_phone'] for row in page_rows])
        return Response({
            'count': rows.count(),
            'page_size': PAGE_SIZE,
            'results': [{**row_data(row), 'blacklist': penalties.blacklist_data(black.get(row['client_phone']))}
                        for row in page_rows],
        })

    def with_imported(self, request, company, rows, query, sort, start):
        """Салон перенёс базу: клиенты из записей + перенесённые без записей, статистика сложена."""
        imported = SalonClient.objects.filter(company=company)
        if query:
            digits = re.sub(r'\D', '', query).lstrip('0')
            match = Q(name__icontains=query)
            if len(digits) >= 3:
                match |= Q(phone__contains=digits)
            imported = imported.filter(match)
        if request.query_params.get('blacklist') == '1':
            imported = imported.filter(phone__in=Penalty.objects.filter(
                company=company, status__in=penalties.ACTIVE).values('phone'))
        everyone = {c.phone: c for c in SalonClient.objects.filter(company=company)}
        items = [merge_imported(row_data(row), everyone.get(row['client_phone'])) for row in rows]
        known = {item['phone'] for item in items}
        # Перенесённые клиенты без записей у нас (с учётом поиска и фильтра)
        items += [merge_imported(row_data(imported_only_row(c)), c) for c in imported if c.phone not in known]
        key = {
            'visits': lambda i: (-i['visits'], i['phone']),
            'paid': lambda i: (-Decimal(i['paid']), i['phone']),
            'name': lambda i: ((i['name'] or '').lower(), i['phone']),
        }.get(sort)
        if key:
            items.sort(key=key)
        else:
            # Последние визиты сверху, без даты — в конце
            items.sort(key=lambda i: (max(i['next_visit'] or '', i['last_visit'] or '', i['first_date'] or ''),
                                      i['phone']), reverse=True)
        page_items = items[start:start + PAGE_SIZE]
        black = penalties.blacklist(company, [item['phone'] for item in page_items])
        return Response({
            'count': len(items),
            'page_size': PAGE_SIZE,
            'results': [{**item, 'blacklist': penalties.blacklist_data(black.get(item['phone']))}
                        for item in page_items],
        })


def most_frequent(appointments, field):
    row = (appointments.filter(status='completed').exclude(**{f'{field}__isnull': True})
           .values(f'{field}__name').annotate(n=Count('id')).order_by('-n', f'{field}__name').first())
    return row[f'{field}__name'] if row else None


class ClientCardView(APIView):
    """GET ?phone= -> статистика, заметка салона и история визитов клиента в этом салоне
    (мастеру, который работает сам, — только визиты к нему)."""
    permission_classes = [IsStaffManagerOrIndependent]

    def get(self, request):
        company = request.staff.company
        visible = scope(request)
        phone = phone_param(request.query_params.get('phone'))
        rows = list(client_rows(company, visible.get('master'), client_phone=phone))
        imported = SalonClient.objects.filter(company=company, phone=phone).first() if request.staff.is_manager else None
        if not rows and imported is None:
            raise StaffError(NOT_FOUND_MESSAGE, status.HTTP_404_NOT_FOUND)
        row = rows[0] if rows else imported_only_row(imported)
        appointments = Appointment.objects.filter(**visible, client_phone=phone)
        history = (appointments.select_related('service', 'master', 'payment')
                   .order_by('-date', '-start_time', '-id')[:MAX_HISTORY])
        note = ClientNote.objects.filter(company=company, phone=phone).first()
        return Response({
            **merge_imported(row_data(row), imported),
            'top_master': most_frequent(appointments, 'master'),
            'top_service': most_frequent(appointments, 'service'),
            'note': note.text if note else '',
            'note_updated_at': note.updated_at.isoformat() if note else None,
            'appointments': [history_item(a) for a in history],
            'blacklist': penalties.blacklist_data(penalties.blacklist(company, [phone]).get(phone)),
            'penalties': [penalties.penalty_row(p) for p in Penalty.objects.filter(company=company, phone=phone)
                          .select_related('appointment__service', 'appointment__master').order_by('-created_at')],
        })


def history_item(a):
    payment = getattr(a, 'payment', None)
    return {
        'id': a.id,
        'date': a.date.isoformat(),
        'start_time': a.start_time.strftime('%H:%M'),
        'status': a.status,
        'service': a.service.name if a.service else None,
        'master': a.master.name if a.master else None,
        'price': str(price_of(a)) if a.service else None,
        'paid': str(payment.amount) if payment else None,
        'notes': a.notes,
    }


class NoteSerializer(serializers.Serializer):
    phone = serializers.CharField()
    text = serializers.CharField(allow_blank=True, max_length=2000, trim_whitespace=True)


class ClientNoteView(APIView):
    """PUT {phone, text} — заметка о клиенте (видна только персоналу салона)."""
    permission_classes = [IsStaffManagerOrIndependent]

    def put(self, request):
        serializer = NoteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        company = request.staff.company
        phone = phone_param(serializer.validated_data['phone'])
        if not Appointment.objects.filter(**scope(request), client_phone=phone).exists():
            raise StaffError(NOT_FOUND_MESSAGE, status.HTTP_404_NOT_FOUND)
        note, _ = ClientNote.objects.update_or_create(
            company=company, phone=phone,
            defaults={'text': serializer.validated_data['text'], 'updated_by': request.user},
        )
        return Response({'note': note.text, 'note_updated_at': note.updated_at.isoformat()})


# --- Чёрный список: действия со штрафом ---

class PenaltyActionSerializer(serializers.Serializer):
    method = serializers.ChoiceField(choices=METHOD_CHOICES, required=False, default='cash')
    note = serializers.CharField(max_length=300, required=False, allow_blank=True, default='')


class PenaltyActionView(APIView):
    """POST pay {method} — штраф оплачен на месте (владелец, админ); DELETE pay — отменить оплату
    (только владелец); POST forgive {note} — простить (владелец, админ)."""
    permission_classes = [IsStaffManager]

    def penalty(self, request, pk):
        penalty = Penalty.objects.select_related('appointment').filter(company=request.staff.company, pk=pk).first()
        if penalty is None:
            raise StaffError('Штраф не найден', status.HTTP_404_NOT_FOUND)
        return penalty

    def post(self, request, pk, action):
        penalty = self.penalty(request, pk)
        serializer = PenaltyActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if penalty.status != 'unpaid':
            raise StaffError('Штраф уже оплачен или прощён')
        if action == 'pay':
            penalties.pay([penalty], method=serializer.validated_data['method'], user=request.user)
        else:
            penalties.forgive(penalty, user=request.user, note=serializer.validated_data['note'])
        penalty.refresh_from_db()
        return Response(penalties.penalty_row(penalty))

    def delete(self, request, pk, action):
        if action != 'pay':
            raise StaffError('Неизвестное действие', status.HTTP_404_NOT_FOUND)
        if request.staff.role != 'owner':
            raise StaffError(NOT_ENOUGH_RIGHTS_MESSAGE, status.HTTP_403_FORBIDDEN)
        penalty = self.penalty(request, pk)
        if penalty.status != 'paid':
            raise StaffError('Штраф не оплачен')
        penalties.cancel_payment(penalty)
        penalty.refresh_from_db()
        return Response(penalties.penalty_row(penalty))


class ClientForgetView(APIView):
    """POST {phone} — удалить данные клиента в этом салоне по его обращению (закон о защите
    персональных данных): записи обезличиваются (остаются для статистики и кассы без имени и
    телефона), заметка, штрафы и связь с Telegram удаляются. Владелец и админ."""
    permission_classes = [IsStaffManager]

    def post(self, request):
        company = request.staff.company
        phone = phone_param(request.data.get('phone'))
        appointments = Appointment.objects.filter(company=company, client_phone=phone)
        imported = SalonClient.objects.filter(company=company, phone=phone)
        if not appointments.exists() and not imported.exists():
            raise StaffError(NOT_FOUND_MESSAGE, status.HTTP_404_NOT_FOUND)
        with transaction.atomic():
            imported.delete()
            ids = list(appointments.values_list('id', flat=True))
            AppointmentTelegram.objects.filter(appointment_id__in=ids).delete()
            # Приходы за штрафы остаются в кассе, но без имени клиента в комментарии
            CashOperation.objects.filter(penalty__appointment_id__in=ids).update(comment='Штраф (данные клиента удалены)')
            Penalty.objects.filter(company=company, phone=phone).delete()
            ClientNote.objects.filter(company=company, phone=phone).delete()
            # Фото работ и «Материалы и детали», напоминания «пора записаться», текст и телефон в отзывах
            for photo in WorkPhoto.objects.filter(appointment_id__in=ids):
                photo.delete()
            RhythmMessage.objects.filter(company=company, phone=phone).delete()
            VisitReview.objects.filter(appointment_id__in=ids).update(phone='', comment='', publish=False)
            count = Appointment.objects.filter(id__in=ids).update(
                client_name=FORGOTTEN_NAME, client_phone='', client_email='', notes='', work_notes='', client=None)
        return Response({'anonymized': count})


class DebtorsView(APIView):
    """GET — должники салона: у кого есть неоплаченные штрафы (владелец, админ).

    Сверху — кто придёт скоро (ближайшая запись): у них долг и получают при визите;
    дальше — по сумме долга. Плюс итоги: общий долг и оплаченные в этом месяце штрафы.
    """
    permission_classes = [IsStaffManager]

    def get(self, request):
        company = request.staff.company
        unpaid = list(Penalty.objects.filter(company=company, status='unpaid')
                      .select_related('appointment__service', 'appointment__master', 'appointment__company')
                      .order_by('-created_at'))
        by_phone = {}
        for p in unpaid:
            by_phone.setdefault(p.phone, []).append(p)
        phones = list(by_phone)

        # Имя — из последней записи клиента; ближайшая запись — первая предстоящая активная
        names, upcoming = {}, {}
        for a in (Appointment.objects.filter(company=company, client_phone__in=phones)
                  .order_by('-date', '-start_time').values('client_phone', 'client_name')):
            names.setdefault(a['client_phone'], a['client_name'])
        now = timezone.localtime()
        for a in (Appointment.objects.filter(company=company, client_phone__in=phones, status__in=ACTIVE_STATUSES)
                  .filter(Q(date__gt=now.date()) | Q(date=now.date(), start_time__gte=now.time()))
                  .select_related('master').order_by('date', 'start_time')):
            upcoming.setdefault(a.client_phone, {
                'id': a.id, 'date': a.date.isoformat(), 'time': a.start_time.strftime('%H:%M'),
                'master': a.master.name if a.master else None,
            })

        results = []
        for phone, items in by_phone.items():
            results.append({
                'phone': phone,
                'name': names.get(phone) or '',
                'debt': money(sum(p.amount for p in items)),
                'next_visit': upcoming.get(phone),
                'penalties': [penalties.penalty_row(p) for p in items],
            })
        # Сначала с ближайшей записью (по времени визита), потом остальные — по долгу
        results.sort(key=lambda r: (r['next_visit'] is None,
                                    (r['next_visit']['date'], r['next_visit']['time']) if r['next_visit'] else ('', ''),
                                    -Decimal(r['debt'])))

        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        paid_month = (Penalty.objects.filter(company=company, status='paid', resolved_at__gte=month_start)
                      .aggregate(total=Sum('amount'))['total'])
        return Response({
            'total_debt': money(sum((p.amount for p in unpaid), Decimal('0'))),
            'debtors': len(results),
            'penalties': len(unpaid),
            'paid_this_month': money(paid_month),
            'results': results,
        })
