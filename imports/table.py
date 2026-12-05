"""Чтение таблицы из файла: Excel (.xlsx) или CSV (разделитель и кодировка — любые распространённые)."""
import csv
import io
from datetime import date, datetime, time

MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 20000
HEADER_SCAN = 15


class TableError(ValueError):
    pass


def cell_text(value):
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def read_xlsx(data):
    try:
        from openpyxl import load_workbook
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise TableError('Не удалось открыть Excel-файл. Сохраните его как .xlsx или .csv и попробуйте ещё раз')
    sheet = book.worksheets[0]
    rows = []
    for row in sheet.iter_rows(values_only=True):
        rows.append(list(row))
        if len(rows) > MAX_ROWS + HEADER_SCAN:
            raise TableError(f'В файле больше {MAX_ROWS} строк — разделите его на части')
    book.close()
    return rows


def read_csv(data):
    for encoding in ('utf-8-sig', 'cp1251'):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise TableError('Не удалось прочитать файл: неизвестная кодировка')
    sample = text[:5000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=';,\t')
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    if len(rows) > MAX_ROWS + HEADER_SCAN:
        raise TableError(f'В файле больше {MAX_ROWS} строк — разделите его на части')
    return rows


def read_table(upload):
    """-> строки файла (списки значений: строки, числа, даты)."""
    if upload is None:
        raise TableError('Выберите файл')
    if upload.size > MAX_BYTES:
        raise TableError('Файл больше 10 МБ — разделите его на части')
    data = upload.read()
    name = (upload.name or '').lower()
    if name.endswith('.xlsx') or data[:2] == b'PK':
        rows = read_xlsx(data)
    elif name.endswith('.xls'):
        raise TableError('Старый формат .xls не поддерживается: откройте файл в Excel и сохраните как .xlsx')
    else:
        rows = read_csv(data)
    rows = [row for row in rows if any(cell_text(v) for v in row)]
    if not rows:
        raise TableError('Файл пустой')
    return rows


def is_temporal(value):
    return isinstance(value, (date, datetime, time))
