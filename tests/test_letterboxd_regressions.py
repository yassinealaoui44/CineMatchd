from src.importers.letterboxd import import_letterboxd_user


def test_header_only_ratings_does_not_drop_watchlist_or_watched(tmp_path, small_artifacts):
    (tmp_path / "ratings.csv").write_text("Name,Year,Rating\n")
    (tmp_path / "watched.csv").write_text("Name,Year\nFilm 0,2000\n")
    (tmp_path / "watchlist.csv").write_text("Name,Year\nFilm 1,2001\n")
    history, unmatched = import_letterboxd_user(tmp_path, small_artifacts.movies)
    assert unmatched.empty
    assert history.catalog_index.tolist() == [0, 1]
    assert history.iloc[0].watched
    assert history.iloc[1].in_watchlist


def test_unmatched_rating_flag_survives_for_expansion(tmp_path, small_artifacts):
    (tmp_path / "ratings.csv").write_text("Name,Year,Rating\nNew Film,2024,4.5\n")
    history, unmatched = import_letterboxd_user(tmp_path, small_artifacts.movies)
    assert history.empty
    assert unmatched.iloc[0].has_rating
    assert unmatched.iloc[0].rating == 4.5
