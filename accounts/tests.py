from django.test import TestCase
from django.urls import reverse


class AuthenticationFlowTests(TestCase):
    def test_signup_routes_new_user_into_import_onboarding(self):
        response = self.client.post(
            reverse("accounts:register"),
            {
                "username": "new-viewer",
                "email": "viewer@example.com",
                "password1": "strong-cinema-password",
                "password2": "strong-cinema-password",
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.resolver_match.view_name, "imports:index")
        self.assertContains(response, "Let's learn your movie taste")
