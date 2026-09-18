from pathlib import PurePath

from django import forms


REQUIRED_FILE_FIELDS = {
    "ratings_file": "ratings.csv",
    "watched_file": "watched.csv",
    "watchlist_file": "watchlist.csv",
}


class LetterboxdImportForm(forms.Form):
    ratings_file = forms.FileField(label="ratings.csv")
    watched_file = forms.FileField(label="watched.csv")
    watchlist_file = forms.FileField(label="watchlist.csv")

    def clean(self):
        cleaned_data = super().clean()

        for field_name, expected_name in REQUIRED_FILE_FIELDS.items():
            upload = cleaned_data.get(field_name)
            if upload is None:
                if field_name not in self.errors:
                    self.add_error(field_name, f"{expected_name} is still required.")
                continue

            supplied_name = PurePath(upload.name).name
            if supplied_name.casefold() != expected_name:
                self.add_error(
                    field_name,
                    f"Choose the Letterboxd file named {expected_name}.",
                )
            elif PurePath(supplied_name).suffix.casefold() != ".csv":
                self.add_error(field_name, "Only CSV files can be imported.")

        return cleaned_data

    def uploads_by_filename(self):
        return {
            filename: self.cleaned_data[field_name]
            for field_name, filename in REQUIRED_FILE_FIELDS.items()
        }
