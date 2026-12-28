from datetime import timedelta
from django.test import TestCase
from io import BytesIO

import pytest
from django.core.files.base import ContentFile
from django.utils import timezone
from openpyxl import load_workbook
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from authentication.factories import FacilitatorFactory, GovernmentWorkerFactory, UserFactory
from issues.factories import AdministrativeRegionFactory, IssueDepartmentFactory
from releases import reporting, versioning
from releases.models import MobileRelease

CATEGORIES_URL = "/issues/issue-categories/"
PROFILE_URL = "/authentication/profile/"


@pytest.fixture(autouse=True)
def media_root(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.LANGUAGE_CODE = "en-us"


def make_release(version_code, version_name, mandatory=False):
    release = MobileRelease(
        version_code=version_code, version_name=version_name, size=3, sha256="x" * 64, mandatory=mandatory
    )
    release.apk.save(f"eMGP-{version_code}.apk", ContentFile(b"apk"), save=False)
    release.save()
    return release


def client_for(user, app_version="v2.0.3 - 4"):
    client = APIClient()
    headers = {"HTTP_AUTHORIZATION": f"Token {Token.objects.get_or_create(user=user)[0].key}"}
    if app_version is not None:
        headers["HTTP_APP_VERSION"] = app_version
    client.credentials(**headers)
    return client


class TestVersionHelpers:
    def test_parse_version(self):
        assert versioning.parse_version("v2.0.3 - 4") == (2, 0, 3)
        assert versioning.parse_version("2.0.10") == (2, 0, 10)
        assert versioning.parse_version("") is None
        assert versioning.parse_version(None) is None
        assert versioning.version_name("v2.0.0 - 3") == "2.0.0"

    def test_is_outdated(self):
        assert versioning.is_outdated("v2.0.0 - 3", "2.0.3")
        assert versioning.is_outdated("2.0.2", "2.0.3")
        assert not versioning.is_outdated("v2.0.3 - 4", "2.0.3")
        assert not versioning.is_outdated("2.0.10", "2.0.3")  # numeric, not alphabetical
        assert versioning.is_outdated("", "2.0.3")  # unknown version
        assert not versioning.is_outdated("2.0.0", None)


@pytest.mark.django_db
class TestRecordAppVersion:
    def test_records_then_refreshes_only_when_needed(self):
        user = UserFactory()
        now = timezone.now()

        assert versioning.record_app_version(user, "v2.0.1 - 3", now)
        user.refresh_from_db()
        assert (user.mobile_app_version, user.mobile_app_seen_at) == ("2.0.1", now)

        # same version a minute later: no write
        assert not versioning.record_app_version(user, "v2.0.1 - 3", now + timedelta(minutes=1))
        # new version: written at once
        assert versioning.record_app_version(user, "v2.0.3 - 4", now + timedelta(minutes=2))
        # same version later on: last seen refreshed
        assert versioning.record_app_version(user, "v2.0.3 - 4", now + timedelta(minutes=30))
        user.refresh_from_db()
        assert user.mobile_app_version == "2.0.3"
        assert user.mobile_app_seen_at == now + timedelta(minutes=30)

    def test_ignores_missing_header(self):
        user = UserFactory()
        assert not versioning.record_app_version(user, "")
        user.refresh_from_db()
        assert user.mobile_app_version == "" and user.mobile_app_seen_at is None


@pytest.mark.django_db
class TestMiddleware:
    def test_records_the_version_without_mandatory_release(self):
        worker = GovernmentWorkerFactory()
        make_release(5, "2.0.3")  # not mandatory

        resp = client_for(worker.user, "v2.0.0 - 3").get(CATEGORIES_URL)

        assert resp.status_code == 200
        worker.user.refresh_from_db()
        assert worker.user.mobile_app_version == "2.0.0"

    def test_records_the_android_version_and_the_phone_sent_by_the_app(self):
        worker = GovernmentWorkerFactory()
        client = client_for(worker.user, "v2.1.0 - 24")
        client.credentials(
            HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
            HTTP_APP_VERSION="v2.1.0 - 24",
            HTTP_DEVICE_OS="android 35",
            HTTP_DEVICE_MODEL="samsung SM-A055F",
        )
        assert client.get(CATEGORIES_URL).status_code == 200
        worker.user.refresh_from_db()
        assert worker.user.mobile_os_version == "Android 15 (API 35)"
        assert worker.user.mobile_device == "samsung SM-A055F"

    def test_refuses_versions_older_than_the_mandatory_release(self):
        worker = GovernmentWorkerFactory()
        make_release(3, "2.0.1")
        make_release(5, "2.0.3", mandatory=True)

        for header in ("v2.0.0 - 3", "v2.0.1 - 3", None):
            resp = client_for(worker.user, header).get(CATEGORIES_URL)
            assert resp.status_code == 401, header
            assert resp.json()["code"] == "app_version_obsolete"
            assert resp.json()["min_version"] == "2.0.3"
            assert resp.json()["url"] == "http://testserver/app/emgp.apk"

        # creating an issue is refused too
        assert client_for(worker.user, "v2.0.0 - 3").post("/issues/", {}, format="json").status_code == 401
        # the refused phone is still recorded, to be followed up
        worker.user.refresh_from_db()
        assert worker.user.mobile_app_version == "2.0.0"

    def test_profile_answers_426_with_a_message_the_old_app_displays(self):
        facilitator = FacilitatorFactory()
        make_release(5, "2.0.3", mandatory=True)

        resp = client_for(facilitator.user, "v2.0.0 - 3").get(PROFILE_URL)

        assert resp.status_code == 426
        assert "2.0.3" in resp.json()["error"]
        assert "http://testserver/app/emgp.apk" in resp.json()["error"]

    def test_current_and_newer_versions_pass(self):
        worker = GovernmentWorkerFactory()
        make_release(5, "2.0.3", mandatory=True)

        assert client_for(worker.user, "v2.0.3 - 4").get(CATEGORIES_URL).status_code == 200
        assert client_for(worker.user, "v2.0.4 - 4").get(CATEGORIES_URL).status_code == 200
        assert client_for(worker.user, "v2.0.3 - 4").get(PROFILE_URL).status_code == 200

    def test_a_later_optional_release_does_not_refuse_the_mandatory_one(self):
        worker = GovernmentWorkerFactory()
        make_release(5, "2.0.3", mandatory=True)
        make_release(6, "2.0.4")

        assert client_for(worker.user, "v2.0.3 - 4").get(CATEGORIES_URL).status_code == 200

    def test_outdated_phones_can_still_log_in_and_update(self):
        worker = GovernmentWorkerFactory()
        make_release(5, "2.0.3", mandatory=True)
        old = client_for(worker.user, "v2.0.0 - 3")

        assert old.get("/api/mobile/latest-version/").status_code == 200
        assert old.get("/app/emgp.apk").status_code == 302
        resp = APIClient().post(
            "/authentication/login/",
            {"username": worker.user.username, "password": "defaultpass123"},
            format="json",
            HTTP_APP_VERSION="v2.0.0 - 3",
        )
        assert resp.status_code == 200

    def test_other_accounts_are_not_concerned(self):
        make_release(5, "2.0.3", mandatory=True)
        manager = UserFactory(grm_manager=True)

        resp = client_for(manager, None).get(CATEGORIES_URL)

        assert resp.status_code == 200
        manager.refresh_from_db()
        assert manager.mobile_app_seen_at is None

    def test_invalid_token_is_left_to_drf(self):
        make_release(5, "2.0.3", mandatory=True)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="Token nope", HTTP_APP_VERSION="v2.0.0 - 3")

        resp = client.get(CATEGORIES_URL)

        assert resp.status_code == 401
        assert "code" not in resp.json()


@pytest.mark.django_db
class TestReporting:
    @pytest.fixture
    def accounts(self):
        country = AdministrativeRegionFactory(name="Bénin")
        atacora = AdministrativeRegionFactory(name="ATACORA", parent=country)
        donga = AdministrativeRegionFactory(name="DONGA", parent=country)
        commune = AdministrativeRegionFactory(name="NATITINGOU", parent=atacora)
        village = AdministrativeRegionFactory(name="TCHOUMI", parent=commune)
        ccgp = IssueDepartmentFactory(name="CCGP")
        now = timezone.now()

        up_to_date = GovernmentWorkerFactory(
            department=ccgp, administrative_region=village,
            user=UserFactory(first_name="A", last_name="Up", mobile_app_version="2.0.3", mobile_app_seen_at=now),
        )
        outdated = FacilitatorFactory(
            role="FC", administrative_region=commune,
            user=UserFactory(first_name="B", last_name="Old", mobile_app_version="2.0.0", mobile_app_seen_at=now),
        )
        never_seen = FacilitatorFactory(role="SC", administrative_region=donga, user=UserFactory(first_name="C", last_name="Never"))
        national = GovernmentWorkerFactory(administrative_region=country, user=UserFactory(mobile_app_version="2.0.1"))
        GovernmentWorkerFactory(administrative_region=village, user=UserFactory(is_active=False))  # ignored
        make_release(3, "2.0.1")
        make_release(5, "2.0.3")
        return up_to_date, outdated, never_seen, national

    def test_account_versions(self, accounts):
        rows = {r.name: r for r in reporting.account_versions()}

        assert len(rows) == 4
        assert rows["A Up"].department == "ATACORA"
        assert rows["A Up"].account_type == "CCGP TCHOUMI"
        assert rows["A Up"].status == reporting.STATUS_UP_TO_DATE
        assert rows["B Old"].department == "ATACORA"
        assert (rows["B Old"].account_type, rows["B Old"].status) == ("FC", reporting.STATUS_OUTDATED)
        assert rows["C Never"].department == "DONGA"
        assert rows["C Never"].status == reporting.STATUS_NEVER_SEEN
        assert accounts[3].user.name in rows and rows[accounts[3].user.name].department == "National"

    def test_summary(self, accounts):
        versions, departments = reporting.version_summary(reporting.account_versions())

        assert versions == [("2.0.3", 1), ("2.0.1", 1), ("2.0.0", 1), ("", 1)]
        assert dict(departments)["ATACORA"] == {"total": 2, "follow_up": 1}
        assert dict(departments)["DONGA"] == {"total": 1, "follow_up": 1}

    def test_workbook_has_one_sheet_per_department_with_accounts_to_follow_up(self, accounts):
        workbook = load_workbook(BytesIO(reporting.build_follow_up_workbook()))

        assert workbook.sheetnames == ["Summary", "ATACORA", "DONGA", "National"]
        atacora = list(workbook["ATACORA"].values)
        assert atacora[0][0] == "Name"
        assert [row[0] for row in atacora[1:]] == ["B Old"]  # the up-to-date account is not listed
        assert atacora[1][5] == "2.0.0" and atacora[1][7] == "To update"
        donga = list(workbook["DONGA"].values)
        assert donga[1][5] == "-" and donga[1][7] == "Never seen"
        summary = list(workbook["Summary"].values)
        assert summary[0][0] == "Latest version: 2.0.3"
        assert ("ATACORA", 1, 2) in summary

    def test_sheet_titles_are_valid_and_unique(self):
        used = set()
        assert reporting._sheet_title("A/B:C", used) == "A-B-C"
        assert reporting._sheet_title("a-b-c", used) == "a-b-c (2)"
        assert len(reporting._sheet_title("x" * 40, used)) == 31


class PhoneTrackingTest(TestCase):
    """Android version and phone of the last use of the app, recorded with the app version."""

    def test_android_labels(self):
        self.assertEqual(versioning.os_label("android 36"), "Android 16 (API 36)")
        self.assertEqual(versioning.os_label("android 33"), "Android 13 (API 33)")
        self.assertEqual(versioning.os_label("android 40"), "Android (API 40)")
        self.assertEqual(versioning.os_label("ios 18"), "")
        self.assertEqual(versioning.os_label(""), "")
        self.assertEqual(versioning.device_label("samsung SM-A055F"), "samsung SM-A055F")
        self.assertEqual(len(versioning.device_label("x" * 100)), 64)

    def test_recorded_and_kept_when_an_older_app_does_not_send_it(self):
        user = UserFactory()
        self.assertTrue(versioning.record_app_version(user, "2.1.0 (24)", os_header="android 33", device_header="samsung SM-A055F"))
        user.refresh_from_db()
        self.assertEqual((user.mobile_os_version, user.mobile_device), ("Android 13 (API 33)", "samsung SM-A055F"))
        # Same values a minute later: nothing written
        self.assertFalse(versioning.record_app_version(user, "2.1.0 (24)", os_header="android 33", device_header="samsung SM-A055F"))
        # Android updated on the phone: written at once
        self.assertTrue(versioning.record_app_version(user, "2.1.0 (24)", os_header="android 35", device_header="samsung SM-A055F"))
        user.refresh_from_db()
        self.assertEqual(user.mobile_os_version, "Android 15 (API 35)")
        # An app without the headers keeps what is known
        versioning.record_app_version(user, "2.0.4 (6)", now=timezone.now() + timedelta(hours=1))
        user.refresh_from_db()
        self.assertEqual((user.mobile_app_version, user.mobile_os_version), ("2.0.4", "Android 15 (API 35)"))

    def test_summary_per_android_version_and_phone(self):
        rows = [
            reporting.AccountVersion("a", "a", "", "CCGP", "", "D", "2.1.0", None, "up_to_date", "Android 13 (API 33)", "samsung SM-A055F"),
            reporting.AccountVersion("b", "b", "", "CCGP", "", "D", "2.1.0", None, "up_to_date", "Android 15 (API 35)", "samsung SM-A055F"),
            reporting.AccountVersion("c", "c", "", "CCGP", "", "D", "", None, "never_seen"),
        ]
        android, devices = reporting.phone_summary(rows)
        self.assertEqual(android, [("Android 15 (API 35)", 1), ("Android 13 (API 33)", 1), ("", 1)])
        self.assertEqual(devices, [("samsung SM-A055F", 2), ("", 1)])
