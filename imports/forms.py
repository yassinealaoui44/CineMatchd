from django import forms

from .zip_upload import read_letterboxd_zip


class LetterboxdImportForm(forms.Form):
    letterboxd_zip = forms.FileField(
        label="Choose your Letterboxd export",
        error_messages={"required": "Choose the ZIP file downloaded from Letterboxd."},
    )

    def clean_letterboxd_zip(self):
        if hasattr(self.files, "getlist") and len(self.files.getlist("letterboxd_zip")) != 1:
            raise forms.ValidationError("Choose one Letterboxd export ZIP.")
        return read_letterboxd_zip(self.cleaned_data["letterboxd_zip"])

    def uploads_by_filename(self):
        return self.cleaned_data["letterboxd_zip"]

    def close_uploads(self):
        for upload in self.cleaned_data.get("letterboxd_zip", {}).values():
            upload.close()
