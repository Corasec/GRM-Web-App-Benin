import hashlib
import io

import pytest
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.management import CommandError, call_command
from django.urls import reverse
from rest_framework.test import APIClient

from releases.models import MobileRelease
from releases.services import publish_release
from releases.tests.apk_factory import build_apk


@pytest.fixture(autouse=True)
def media_root(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    return settings.MEDIA_ROOT


def make_release(version_code, mandatory=False):
    release = MobileRelease(
        version_code=version_code, version_name=f"2.0.{version_code}", size=3, sha256="x" * 64, mandatory=mandatory
    )
    release.apk.save(f"eMGP-{version_code}.apk", ContentFile(b"apk"), save=False)
    release.save()
    return release


@pytest.mark.django_db
class TestLatestVersionAPI:
    url = "/api/mobile/latest-version/"

    def test_no_release_yet(self):
        assert APIClient().get(self.url).status_code == 204

    def test_returns_the_latest_release_without_authentication(self):
        make_release(3)
        make_release(5)

        response = APIClient().get(self.url)

        assert response.status_code == 200
        data = response.json()
        assert data["version_code"] == 5
        assert data["version_name"] == "2.0.5"
        assert data["url"] == "http://testserver/media/apk/eMGP-5.apk"
        assert data["min_version_code"] == 0

    def test_min_version_code_is_the_latest_mandatory_release(self):
        make_release(3, mandatory=True)
        make_release(4, mandatory=True)
        make_release(5)

        assert APIClient().get(self.url).json()["min_version_code"] == 4

    def test_url_name(self):
        assert reverse("releases:latest-version") == self.url


@pytest.mark.django_db
class TestFixedDownloadLink:
    def test_redirects_to_the_latest_apk(self, client):
        make_release(3)
        make_release(4)

        response = client.get("/app/emgp.apk")

        assert response.status_code == 302
        assert response["Location"] == "/media/apk/eMGP-4.apk"

    def test_404_without_release(self, client):
        assert client.get("/app/emgp.apk").status_code == 404


@pytest.mark.django_db
class TestPublishApkCommand:
    def test_publishes_the_apk_with_the_version_read_from_it(self, tmp_path, media_root):
        apk = tmp_path / "upload.apk"
        apk.write_bytes(build_apk(version_code=3, version_name="2.0.1"))

        call_command("publish_apk", str(apk), "--notes", "Fix")

        release = MobileRelease.objects.get()
        assert (release.version_code, release.version_name, release.notes, release.mandatory) == (3, "2.0.1", "Fix", False)
        assert release.apk.name == "apk/eMGP-2.0.1.apk"
        assert (media_root / "apk" / "eMGP-2.0.1.apk").read_bytes() == apk.read_bytes()
        assert release.size == apk.stat().st_size
        assert release.sha256 == hashlib.sha256(apk.read_bytes()).hexdigest()

    def test_mandatory_flag(self, tmp_path):
        apk = tmp_path / "upload.apk"
        apk.write_bytes(build_apk())

        call_command("publish_apk", str(apk), "--mandatory")

        assert MobileRelease.objects.get().mandatory is True

    def test_refuses_a_missing_file(self, tmp_path):
        with pytest.raises(CommandError, match="not found"):
            call_command("publish_apk", str(tmp_path / "none.apk"))

    def test_reports_validation_errors(self, tmp_path):
        fake = tmp_path / "eMGP.apk"
        fake.write_bytes(b"not a zip")

        with pytest.raises(CommandError, match="not a valid APK"):
            call_command("publish_apk", str(fake))
        assert not MobileRelease.objects.exists()


@pytest.mark.django_db
class TestPublishRelease:
    def test_version_code_must_increase(self):
        make_release(3)

        with pytest.raises(ValidationError, match="must be newer"):
            publish_release(io.BytesIO(build_apk(version_code=3, version_name="2.0.9")))
        assert MobileRelease.objects.count() == 1

    def test_only_the_emgp_app(self):
        with pytest.raises(ValidationError, match="not the eMGP app"):
            publish_release(io.BytesIO(build_apk(package="com.other.app")))

    def test_newer_version_is_published(self):
        make_release(3)

        release = publish_release(io.BytesIO(build_apk(version_code=4, version_name="2.0.2")), notes="n")

        assert MobileRelease.latest() == release
        assert release.version_name == "2.0.2"


@pytest.mark.django_db
def test_deleting_a_release_removes_its_file(media_root):
    release = make_release(3)
    path = media_root / release.apk.name
    assert path.exists()

    release.delete()

    assert not path.exists()
