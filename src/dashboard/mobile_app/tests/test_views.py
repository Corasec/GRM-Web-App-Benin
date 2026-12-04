import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from authentication.factories import UserFactory
from grm.test_storage import FILE_SYSTEM_STORAGES
from grm.tests.base import DashboardTestCase
from releases.models import MobileRelease
from releases.tests.apk_factory import build_apk


def url(name, *args):
    return reverse(f"dashboard:mobile_app:{name}", args=args)


def apk_upload(**kwargs):
    return SimpleUploadedFile("app-release.apk", build_apk(**kwargs), content_type="application/octet-stream")


# Real files: the APK is stored, then deleted with its release
@override_settings(MEDIA_ROOT=tempfile.mkdtemp(), STORAGES=FILE_SYSTEM_STORAGES, LANGUAGE_CODE="en-us")
class MobileAppViewsTest(DashboardTestCase):
    def setUp(self):
        super().setUp()
        self.owner = UserFactory(grm_owner=True)

    def test_only_owner_and_superuser(self):
        assert self.get(url("home"), user=UserFactory(grm_manager=True)).status_code == 403
        assert self.get(url("home"), user=self.owner).status_code == 200
        assert self.get(url("home"), user=UserFactory(is_superuser=True)).status_code == 200
        resp = self.post(url("upload"), {"apk": apk_upload()}, user=UserFactory(grm_manager=True))
        assert resp.status_code == 403
        assert not MobileRelease.objects.exists()

    def test_upload_publishes_the_version_read_from_the_apk(self):
        resp = self.post(
            url("upload"), {"apk": apk_upload(version_code=3, version_name="2.0.1"), "notes": "Fix"}, user=self.owner
        )

        assert resp.status_code == 302
        release = MobileRelease.objects.get()
        assert (release.version_code, release.version_name, release.notes, release.mandatory) == (3, "2.0.1", "Fix", False)
        home = self.get(url("home"), user=self.owner).content.decode()
        assert "2.0.1" in home
        assert "http://testserver/app/emgp.apk" in home

    def test_upload_errors_are_shown_on_the_form(self):
        self.post(url("upload"), {"apk": apk_upload(version_code=3)}, user=self.owner)

        resp = self.post(url("upload"), {"apk": apk_upload(version_code=3, version_name="2.0.9")}, user=self.owner)

        assert resp.status_code == 200
        assert "must be newer" in resp.content.decode()
        assert MobileRelease.objects.count() == 1

    def test_toggle_mandatory_and_delete(self):
        self.post(url("upload"), {"apk": apk_upload()}, user=self.owner)
        release = MobileRelease.objects.get()

        self.post(url("action", release.pk, "mandatory"), {}, user=self.owner)
        release.refresh_from_db()
        assert release.mandatory is True

        self.post(url("action", release.pk, "delete"), {}, user=self.owner)
        assert not MobileRelease.objects.exists()

    def test_sidebar_link_for_the_owner(self):
        assert url("home") in self.get(url("home"), user=self.owner).content.decode()

    def test_versions_summary_and_excel_export(self):
        from io import BytesIO

        from openpyxl import load_workbook

        from authentication.factories import FacilitatorFactory
        from issues.factories import AdministrativeRegionFactory

        self.post(url("upload"), {"apk": apk_upload(version_code=5, version_name="2.0.3")}, user=self.owner)
        from issues.models import AdministrativeRegion

        country = AdministrativeRegion.objects.filter(parent=None).first() or AdministrativeRegionFactory(name="Bénin")
        alibori = AdministrativeRegionFactory(name="ALIBORI", parent=country)
        FacilitatorFactory(role="FC", administrative_region=alibori, user=UserFactory(first_name="Old", last_name="Phone", mobile_app_version="2.0.0"))
        FacilitatorFactory(role="SC", administrative_region=alibori, user=UserFactory(mobile_app_version="2.0.3"))

        home = self.get(url("home"), user=self.owner).content.decode()
        assert "Versions installed on the phones" in home
        assert "ALIBORI" in home

        assert self.get(url("versions-export"), user=UserFactory(grm_manager=True)).status_code == 403
        resp = self.get(url("versions-export"), user=self.owner)
        assert resp.status_code == 200
        assert resp["Content-Disposition"].startswith('attachment; filename="emgp-versions-')
        workbook = load_workbook(BytesIO(resp.content))
        assert workbook.sheetnames == ["Summary", "ALIBORI"]
        assert [row[0] for row in list(workbook["ALIBORI"].values)[1:]] == ["Old Phone"]
