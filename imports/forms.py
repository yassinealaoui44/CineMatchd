from django import forms


REQUIRED_FILENAMES = ("ratings.csv", "watched.csv", "watchlist.csv")


class MultipleFileInput(forms.FileInput):
    allow_multiple_selected = True


class LetterboxdFilesField(forms.FileField):
    widget = MultipleFileInput

    def clean(self, data, initial=None):
        uploads = data if isinstance(data, (list, tuple)) else [data] if data else []
        files_by_name = {}
        errors = []

        for upload in uploads:
            try:
                upload = super().clean(upload, initial)
            except forms.ValidationError as error:
                errors.extend(error.messages)
                continue

            name = upload.name.casefold()
            if name not in REQUIRED_FILENAMES:
                errors.append(f"Unexpected file: {upload.name}. Choose only the three required CSV files.")
            elif name in files_by_name:
                errors.append(f"Duplicate file: {name}. Choose exactly one of each required file.")
            else:
                files_by_name[name] = upload

        for name in REQUIRED_FILENAMES:
            if name not in files_by_name:
                errors.append(f"{name} is still required.")

        if errors:
            raise forms.ValidationError(errors)
        return files_by_name


class LetterboxdImportForm(forms.Form):
    letterboxd_files = LetterboxdFilesField(label="Choose the three Letterboxd CSV files")

    def uploads_by_filename(self):
        return self.cleaned_data["letterboxd_files"]
