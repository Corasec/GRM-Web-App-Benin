import re
import string
from datetime import datetime
from operator import itemgetter

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import connection
from django.template.defaultfilters import date as _date
from django.template.defaultfilters import filesizeformat
from django.utils import translation

# from openpyxl import load_workbook
# from openpyxl.utils.cell import range_boundaries
# note that we import 'Workbook' from spire
# keep in mind in case you want to import a class wih the same name from another package
# from spire.xls import *
# from spire.xls.common import *


def sort_dictionary_list_by_field(list_to_be_sorted, field, reverse=False):
    return sorted(list_to_be_sorted, key=itemgetter(field), reverse=reverse)


def get_month_range(start, end=datetime.now(), fmt="Y F"):
    start = start.month + 12 * start.year
    end = end.month + 12 * end.year
    months = list()
    for month in range(start - 1, end):
        y, m = divmod(month, 12)
        months.insert(0, (f"{y}-{m + 1}", _date(datetime(y, m + 1, 1), fmt)))
    return months


def get_choices(query_result, empty_choice=True):
    choices = [(i.id, i.name) for i in query_result]
    if empty_choice:
        choices = [("", "")] + choices
    return choices


def get_choices_select2(query_result, empty_choice=True):
    choices = [{"id": i.id, "value": i.name} for i in query_result]
    if empty_choice:
        choices = [{"id": "", "value": ""}] + choices
    return choices


def get_issue_select_options_choices(model_class, parent_id=None, empty_choice=True):
    from django.apps import apps

    query_result = apps.get_model("issues", model_class).objects.filter(parent=parent_id)
    return get_choices_select2(query_result, empty_choice)


# Several numbers in one field ("97 00 00 00 / 66 00 00 00"): the first one is kept.
_PHONE_SEPARATORS = re.compile(r"\s*(?:/|,|;|\n|\bou\b|\bet\b)\s*", re.IGNORECASE)


def _country_code(country_calling_code=None):
    code = "".join(ch for ch in str(country_calling_code or settings.COUNTRY_CALLING_CODE or "") if ch.isdigit())
    return code[2:] if code.startswith("00") else code


def clean_phone_number(phone_number, country_calling_code=None):
    """
    Phone number as stored on an account: one number, national format grouped by two digits.

    - several numbers in the field: the first one is kept;
    - Benin numbering of November 2024: the former 8-digit numbers get the ``01`` prefix
      (``PHONE_LEGACY_PREFIX``), with or without the country code: ``97 00 00 00`` ->
      ``01 97 00 00 00``;
    - a foreign number keeps its international format (``+33 6...`` -> ``+336...``);
    - anything else is returned unchanged (stripped), to be checked by hand.
    Returns ``""`` when there is no digit.
    """
    raw = str(phone_number or "").strip()  # an Excel cell may hold a number
    if not any(ch.isdigit() for ch in raw):
        return ""
    code = _country_code(country_calling_code)
    prefix = getattr(settings, "PHONE_LEGACY_PREFIX", "")
    national_length = 8 + len(prefix)
    # More digits than one full number (country code included): several numbers, keep the first.
    if sum(ch.isdigit() for ch in raw) > len(code) + national_length + 2:
        parts = [part for part in _PHONE_SEPARATORS.split(raw) if sum(ch.isdigit() for ch in part) >= 8]
        raw = parts[0].strip() if parts else raw
    digits = "".join(ch for ch in raw if ch.isdigit())
    international = raw.startswith("+") or digits.startswith("00")
    if digits.startswith("00"):
        digits = digits[2:]

    if code and digits.startswith(code) and len(digits) - len(code) in (8, national_length):
        digits = digits[len(code):]
    elif international:
        return f"+{digits}"

    if prefix and len(digits) == 8:
        digits = prefix + digits
    if len(digits) == national_length and (not prefix or digits.startswith(prefix)):
        return " ".join(digits[i:i + 2] for i in range(0, len(digits), 2))
    return raw


def normalize_phone_number(phone_number, country_calling_code=None):
    """
    Return ``phone_number`` in international format (``+<country code><number>``), for sending.

    Accepted inputs (Benin examples): ``+229 01 97 00 00 00``, ``00229 0197000000``,
    ``2290197000000``, the national format ``01 97 00 00 00`` and the former 8-digit numbers
    (``97 00 00 00``, given the ``01`` prefix). With several numbers, the first one is used.
    The country code comes from ``settings.COUNTRY_CALLING_CODE`` (``229``, ``+229`` or ``00229``).
    Returns ``""`` when there is no digit.
    """
    cleaned = clean_phone_number(phone_number, country_calling_code)
    digits = "".join(ch for ch in cleaned if ch.isdigit())
    if not digits:
        return ""
    if cleaned.startswith("+"):
        return f"+{digits}"

    code = _country_code(country_calling_code)
    if not code:
        return f"+{digits}"
    # Already prefixed with the country code (longer than a national number)
    if digits.startswith(code) and len(digits) - len(code) >= 8:
        return f"+{digits}"
    return f"+{code}{digits}"


def reset_sequences():
    with connection.cursor() as cursor:
        for table_name in [
            'issues_administrativelevel',
            'issues_issuedepartment',
            'issues_issuedepartmentadministrativelevel',
        ]:
            cursor.execute(
                f"""
                SELECT setval(pg_get_serial_sequence('{table_name}', 'id'), 
                              (SELECT COALESCE(MAX(id), 1) FROM {table_name}));
            """
            )


def email_is_valid(email):
    try:
        validate_email(email)
        return True
    except ValidationError:
        return False


def filesizeformat_en(value):
    """Return file size in English (MB, GB, etc.) regardless of active locale."""
    with translation.override("en"):
        return filesizeformat(value)
