import io
import zipfile

import pytest

from releases.apk import ApkError, ApkInfo, read_apk_info
from releases.tests.apk_factory import build_apk


@pytest.mark.parametrize("utf8", [False, True])
@pytest.mark.parametrize("stripped", [False, True])
def test_reads_package_and_version_from_the_manifest(utf8, stripped):
    apk = build_apk(version_code=7, version_name="2.1.0", utf8=utf8, stripped=stripped)

    assert read_apk_info(io.BytesIO(apk)) == ApkInfo("com.setcobj.grmapp", 7, "2.1.0")


def test_rejects_a_file_that_is_not_a_zip():
    with pytest.raises(ApkError):
        read_apk_info(io.BytesIO(b"not a zip"))


def test_rejects_a_zip_without_manifest():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("readme.txt", "hello")
    with pytest.raises(ApkError):
        read_apk_info(buffer)


def test_rejects_a_text_manifest():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("AndroidManifest.xml", "<manifest/>")
    with pytest.raises(ApkError):
        read_apk_info(buffer)
