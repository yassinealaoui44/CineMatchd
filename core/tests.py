from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from imports.models import ImportJob


User = get_user_model()


class V1FlowTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="cinephile",
            email="cinephile@example.com",
            password="strong-cinema-password",
        )

    def test_anonymous_home_redirects_to_login(self):
        response = self.client.get(reverse("core:home"))
        self.assertRedirects(
            response,
            f"{reverse('accounts:login')}?next={reverse('core:home')}",
        )

    def test_global_footer_contains_attribution_developer_and_version(self):
        response = self.client.get(reverse("accounts:login"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<footer class="site-footer">', html=False)
        self.assertContains(
            response,
            "This product uses the TMDB API but is not endorsed or certified by TMDB.",
        )
        self.assertContains(
            response,
            "This product uses Letterboxd data but is not endorsed or certified by Letterboxd.",
        )
        self.assertContains(response, 'href="https://boxd.it/bKB4B"', html=False)
        self.assertContains(response, 'target="_blank"', html=False)
        self.assertContains(response, 'rel="noopener noreferrer"', html=False)
        self.assertContains(response, "CineMatchd V1")

    def test_user_without_import_is_sent_to_onboarding(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("core:home"))
        self.assertRedirects(response, reverse("imports:index"))

    def test_imported_user_sees_only_two_main_choices(self):
        ImportJob.objects.create(
            user=self.user,
            status=ImportJob.Status.COMPLETED,
        )
        self.client.force_login(self.user)
        response = self.client.get(reverse("core:home"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Top 10 Recommendations")
        self.assertContains(response, "More Like This")
        self.assertNotContains(response, "Your Library")
        self.assertNotContains(response, "For You")
        self.assertNotContains(response, "Taste Profile")
