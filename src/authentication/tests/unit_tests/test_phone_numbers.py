"""Phone numbers of the accounts: one number, 01 prefix of the 2024 Benin numbering, correction command."""

from io import StringIO

from django.core.management import call_command
from django.test import TestCase, override_settings

from authentication.factories import UserFactory
from authentication.models import User
from grm.utils import clean_phone_number, normalize_phone_number


@override_settings(COUNTRY_CALLING_CODE="229", PHONE_LEGACY_PREFIX="01")
class CleanPhoneNumberTest(TestCase):
    def test_former_eight_digit_numbers_get_the_prefix(self):
        for value in ("97 00 00 00", "97000000", "+229 97 00 00 00", "22997000000", "00229 97000000", 97000000):
            with self.subTest(value=value):
                self.assertEqual(clean_phone_number(value), "01 97 00 00 00")

    def test_current_numbers_kept(self):
        for value in ("01 97 00 00 00", "0197000000", "+229 01 97 00 00 00", "2290197000000", "01-97.00 00/00"):
            with self.subTest(value=value):
                self.assertEqual(clean_phone_number(value), "01 97 00 00 00")

    def test_first_of_several_numbers(self):
        for value in ("97 00 00 00 / 66 11 22 33", "97000000/66112233/95000000", "0197000000 ou 0166000000"):
            with self.subTest(value=value):
                self.assertEqual(clean_phone_number(value), "01 97 00 00 00")

    def test_foreign_and_unknown_numbers(self):
        self.assertEqual(clean_phone_number("+33 6 12 34 56 78"), "+33612345678")
        self.assertEqual(clean_phone_number("123"), "123")
        self.assertEqual(clean_phone_number(""), "")
        self.assertEqual(clean_phone_number(None), "")

    def test_sending_format(self):
        self.assertEqual(normalize_phone_number("97 00 00 00 / 66 11 22 33"), "+2290197000000")
        self.assertEqual(normalize_phone_number("+229 97 00 00 00"), "+2290197000000")

    @override_settings(PHONE_LEGACY_PREFIX="")
    def test_prefix_can_be_disabled(self):
        self.assertEqual(clean_phone_number("97 00 00 00"), "97 00 00 00")
        self.assertEqual(normalize_phone_number("97 00 00 00"), "+22997000000")


@override_settings(COUNTRY_CALLING_CODE="229", PHONE_LEGACY_PREFIX="01")
class AccountPhoneNumberTest(TestCase):
    def test_saved_in_national_format(self):
        user = UserFactory(phone_number="97 00 00 00 / 66 11 22 33")
        user.refresh_from_db()
        self.assertEqual(user.phone_number, "01 97 00 00 00")

    def test_correction_command(self):
        legacy = UserFactory()
        several = UserFactory()
        current = UserFactory(phone_number="01 66 00 00 00")
        odd = UserFactory()
        # As in a database filled before the correction (update() skips the normalisation of save())
        User.objects.filter(id=legacy.id).update(phone_number="97000000")
        User.objects.filter(id=several.id).update(phone_number="95 00 00 00 / 66 00 00 01")
        User.objects.filter(id=odd.id).update(phone_number="123")

        out = StringIO()
        call_command("fix_phone_numbers", stdout=out)
        self.assertIn("Dry run: 2 account(s) would change", out.getvalue())
        self.assertEqual(User.objects.get(id=legacy.id).phone_number, "97000000")

        out = StringIO()
        call_command("fix_phone_numbers", "--apply", stdout=out)
        report = out.getvalue()
        self.assertIn("corrected: 1", report)
        self.assertIn("several numbers, first kept: 1", report)
        self.assertIn(f"to check: {odd.email}", report)
        self.assertNotIn("123", report.replace(odd.email, ""))
        self.assertEqual(User.objects.get(id=legacy.id).phone_number, "01 97 00 00 00")
        self.assertEqual(User.objects.get(id=several.id).phone_number, "01 95 00 00 00")
        self.assertEqual(User.objects.get(id=current.id).phone_number, "01 66 00 00 00")
