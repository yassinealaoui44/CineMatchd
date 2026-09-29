from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.cache import never_cache

from imports.access import completed_import_required
from movies.models import Movie

from .services import get_more_like_this, get_top_recommendations, search_catalog


@never_cache
@completed_import_required
def top_ten(request):
    recommendations = []
    recommendation_error = ""
    try:
        recommendations = get_top_recommendations(request.user, n=10)
    except ValueError:
        recommendation_error = (
            "CineMatchd needs at least one highly rated movie before it can "
            "build your Top 10. Update your Letterboxd data and try again."
        )

    return render(
        request,
        "recommendations/top10.html",
        {
            "recommendations": recommendations,
            "recommendation_error": recommendation_error,
        },
    )


@never_cache
@completed_import_required
def more_like_this(request):
    query = request.GET.get("q", "").strip()
    seed_id = request.GET.get("seed", "").strip()
    search_results = search_catalog(query) if query and not seed_id else []
    seed_movie = None
    recommendations = []
    recommendation_error = ""

    if seed_id:
        seed_movie = get_object_or_404(Movie, pk=seed_id)
        try:
            recommendations = get_more_like_this(request.user, seed_movie, n=10)
        except ValueError:
            recommendation_error = (
                "CineMatchd needs at least one highly rated movie before it can "
                "adapt similar movies to your taste."
            )

    return render(
        request,
        "recommendations/more_like_this.html",
        {
            "query": query,
            "search_results": search_results,
            "seed_movie": seed_movie,
            "recommendations": recommendations,
            "recommendation_error": recommendation_error,
        },
    )


@never_cache
@completed_import_required
def movie_autocomplete(request):
    query = request.GET.get("q", "")
    movies = search_catalog(query, limit=10)
    return JsonResponse(
        {
            "results": [
                {
                    "id": movie.pk,
                    "catalog_index": movie.catalog_index,
                    "tmdb_id": movie.tmdb_id,
                    "title": movie.title,
                    "year": movie.year,
                    "poster_url": movie.get_poster_url(size="w92"),
                }
                for movie in movies
            ]
        }
    )
