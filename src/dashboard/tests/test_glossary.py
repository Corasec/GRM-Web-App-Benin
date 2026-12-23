"""
French glossary of the dashboard: Plainte (issue), Comité (department), Escalader, En retard; the
libraries (tables, select boxes, dates) in French.
"""

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase
from django.utils import translation
from django.utils.translation import gettext

PO_FILE = Path(settings.BASE_DIR) / "locale" / "fr" / "LC_MESSAGES" / "django.po"
# Words of the old vocabulary; a translation may only keep them in the listed messages.
FORBIDDEN = re.compile(r"\b(probl[eè]mes?|griefs?|r[ée]clamations?|remont(?:er|ée?s?)|gestionnaires? de cas|d[ée]samorc\w*)\b", re.I)
ALLOWED = {
    # A technical problem, not an issue.
    "We track these errors automatically, but if the problem persists feel free to contact us. "
    "In the meantime, try refreshing.",
}


def translations():
    content = PO_FILE.read_text(encoding="utf-8")
    for match in re.finditer(r'^msgid ((?:".*"\n)+)(?:msgid_plural (?:".*"\n)+)?((?:msgstr(?:\[\d\])? (?:".*"\n)+)+)', content, re.M):
        msgid = "".join(re.findall(r'"(.*)"', match.group(1)))
        msgstr = "".join(re.findall(r'"(.*)"', match.group(2)))
        if msgid:
            yield msgid, msgstr


class GlossaryTest(SimpleTestCase):
    def test_glossary_terms(self):
        with translation.override("fr"):
            self.assertEqual(gettext("Issue"), "Plainte")
            self.assertEqual(gettext("Issues"), "Plaintes")
            self.assertEqual(gettext("Review Issues"), "Liste des plaintes")
            self.assertEqual(gettext("New Issue"), "Nouvelle plainte")
            self.assertEqual(gettext("Department"), "Comité")
            self.assertEqual(gettext("Administrative department"), "Département")
            self.assertEqual(gettext("Open Issues"), "Plaintes en cours")
            self.assertEqual(gettext("The issue was successfully escalated."), "La plainte a été escaladée.")

    def test_no_old_vocabulary_in_translations(self):
        offending = [
            (msgid, msgstr)
            for msgid, msgstr in translations()
            if msgid not in ALLOWED and FORBIDDEN.search(msgstr)
        ]
        self.assertEqual(offending, [])

    def test_every_message_is_translated(self):
        self.assertEqual([msgid for msgid, msgstr in translations() if not msgstr], [])

    def test_libraries_in_french(self):
        layout = (Path(settings.BASE_DIR) / "dashboard" / "templates" / "layouts" / "foot.html").read_text()
        for asset in ("moment/locale/fr.js", "select2/js/i18n/fr.js", "datatables/locale/fr.json"):
            self.assertIn(asset, layout)
