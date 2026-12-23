"""
Translated strings written inside inline <script> blocks must be escaped for JavaScript.

A French translation such as « Échec de l'envoi » placed raw inside a single-quoted JS string ends
the string early: the whole script of the page fails with a syntax error and the page stays empty.
The test suite runs in English, so these pages looked fine in the tests while broken in production.
"""

import re
from pathlib import Path

from django.conf import settings
from django.test import override_settings
from django.urls import reverse

from authentication.factories import UserFactory
from grm.tests.base import DashboardTestCase

SCRIPT_BLOCK = re.compile(r"<script\b[^>]*>(.*?)</script>", re.S)
TRANSLATE_TAG = re.compile(r"\{%\s*(?:trans|translate|blocktrans|blocktranslate)\b[^%]*%\}")


def project_templates():
    root = Path(settings.BASE_DIR)
    for path in sorted(root.glob("*/templates/**/*.html")):
        if "venv" not in path.parts:
            yield path


class TranslatedStringsInScriptsTest(DashboardTestCase):
    def test_no_raw_translate_tag_inside_script_blocks(self):
        offenders = []
        for path in project_templates():
            source = path.read_text(encoding="utf-8")
            for block in SCRIPT_BLOCK.finditer(source):
                for tag in TRANSLATE_TAG.finditer(block.group(1)):
                    # `{% translate "x" as var %}` prints nothing: allowed.
                    if " as " in tag.group(0):
                        continue
                    line = source[: block.start(1) + tag.start()].count("\n") + 1
                    offenders.append(f"{path.relative_to(settings.BASE_DIR)}:{line}: {tag.group(0)}")
        self.assertEqual(
            offenders,
            [],
            "Use {{ _(\"...\")|escapejs }} for translated text inside <script> blocks.",
        )


@override_settings(LANGUAGE_CODE="fr", LANGUAGES=[("fr", "Français")])
class FrenchPagesScriptsTest(DashboardTestCase):
    """The two pages broken by an apostrophe in production render an escaped string in French."""

    def setUp(self):
        super().setUp()
        self.manager = UserFactory(grm_manager=True)
        self.client.force_login(self.manager)
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "fr"

    def assert_scripts_escape(self, url, french_text):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        scripts = "".join(SCRIPT_BLOCK.findall(response.content.decode("utf-8")))
        self.assertNotIn(french_text, scripts)
        self.assertIn(french_text.replace("'", "\\u0027"), scripts)

    def test_performance_dashboard(self):
        self.assert_scripts_escape(
            reverse("dashboard:performance_diagnostics:dashboard"), "Échec de l'envoi des notifications"
        )

    def test_user_management(self):
        self.assert_scripts_escape(
            reverse("dashboard:user_management:home"),
            "Une erreur s'est produite lors de la création de l'utilisateur.",
        )
