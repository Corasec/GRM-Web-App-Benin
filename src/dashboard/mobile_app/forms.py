from django import forms
from django.utils.translation import gettext_lazy as _


class ApkUploadForm(forms.Form):
    apk = forms.FileField(
        label=_("APK file"),
        help_text=_("The version (versionCode, versionName) is read from the file."),
        widget=forms.ClearableFileInput(attrs={"accept": ".apk,application/vnd.android.package-archive"}),
    )
    notes = forms.CharField(
        label=_("What changed"), required=False, widget=forms.Textarea(attrs={"rows": 3}), max_length=1000
    )
    mandatory = forms.BooleanField(
        label=_("Mandatory update"),
        required=False,
        help_text=_(
            "Older versions cannot postpone it, and the server refuses their data from now on "
            "(phones without self-update, such as 2.0.0, must uninstall and reinstall)."
        ),
    )
