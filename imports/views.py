"""Перенос базы из Altegio или Excel: POST файл -> что будет перенесено; с commit=1 — перенос."""
import json

from rest_framework.response import Response
from rest_framework.views import APIView

from dashboard.errors import StaffError
from dashboard.permissions import IsStaffManager
from .fields import FIELDS, KINDS
from .service import run
from .table import TableError, read_table


def parse_mapping(kind, raw):
    """mapping из формы: {"phone": 2, "name": null, …} — только известные поля и номера колонок."""
    if not raw:
        return None
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        raise StaffError('Неверное сопоставление колонок')
    if not isinstance(data, dict):
        raise StaffError('Неверное сопоставление колонок')
    mapping = {}
    for key, *_ in FIELDS[kind]:
        index = data.get(key)
        mapping[key] = index if isinstance(index, int) and 0 <= index < 200 else None
    return mapping


class ImportView(APIView):
    """multipart: file, kind=clients|services|appointments, mapping (JSON, необязательно), commit=1, assign_all=0|1"""
    permission_classes = [IsStaffManager]

    def post(self, request):
        kind = request.data.get('kind')
        if kind not in KINDS:
            raise StaffError('Неизвестный тип данных')
        try:
            rows = read_table(request.FILES.get('file'))
        except TableError as exc:
            raise StaffError(str(exc))
        commit = str(request.data.get('commit')) in ('1', 'true')
        options = {}
        if kind == 'services':
            options['assign_all'] = str(request.data.get('assign_all', '1')) in ('1', 'true')
        result = run(kind, request.staff.company, rows, parse_mapping(kind, request.data.get('mapping')),
                     commit=commit, **options)
        if commit and result['missing']:
            raise StaffError('Укажите колонки: ' + ', '.join(result['missing']))
        return Response({**result, 'committed': commit})
