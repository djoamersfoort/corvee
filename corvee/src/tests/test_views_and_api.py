from datetime import date, timedelta
from unittest.mock import MagicMock, patch

import jwt
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from corvee.src.mixins import has_required_role
from corvee.src.models import AuditLog, Persoon


class ViewTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            username="viewer", password="password"
        )
        self.client.force_login(self.user)

    def test_pages_use_local_stylesheets_and_do_not_load_jquery(self):
        response = self.client.get(reverse("main"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "jquery", status_code=200)
        self.assertContains(response, 'id="nav-toggle"')
        self.assertContains(response, 'href="/static/animate-3.7.0.min.css"')
        self.assertContains(response, 'href="/static/materia-bootstrap-4.min.css"')
        self.assertNotContains(response, "cdnjs.cloudflare.com")
        self.assertNotContains(response, "bootswatch.com/4")

    def test_html_mutation_forms_include_csrf_tokens(self):
        person = self.create_person("Member", selected=True)

        main_response = self.client.get(reverse("main"))
        for endpoint in ("renew", "acknowledge", "insufficient", "absent"):
            args = [] if endpoint == "renew" else [person.pk]
            with self.subTest(endpoint=endpoint):
                self.assertContains(
                    main_response,
                    f'<form method="post" action="{reverse(endpoint, args=args)}"',
                )
        self.assertContains(main_response, 'name="csrfmiddlewaretoken"')
        self.assertContains(
            main_response,
            f'<form method="post" action="{reverse("logoff")}">',
        )
        self.assertContains(main_response, ">Uitloggen</button>")

        members_response = self.client.get(reverse("leden"))
        self.assertContains(
            members_response,
            f'<form method="post" action="{reverse("punishment", args=[person.pk])}"',
        )
        self.assertContains(members_response, 'name="csrfmiddlewaretoken"')

    def create_person(self, first_name, **kwargs):
        kwargs.setdefault("last_name", "Member")
        kwargs.setdefault("latest", timezone.now())
        return Persoon.objects.create(
            first_name=first_name,
            **kwargs,
        )

    def _set_oauth_session(self):
        session = self.client.session
        session["oauth_state"] = "state"
        session["code_verifier"] = "verifier"
        session.save()

    def test_main_lists_selected_people_in_latest_order(self):
        later = self.create_person(
            "Later", selected=True, latest=timezone.now() - timedelta(days=1)
        )
        earlier = self.create_person(
            "Earlier", selected=True, latest=timezone.now() - timedelta(days=5)
        )
        self.create_person("Not selected")

        response = self.client.get(reverse("main"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["object_list"]), [earlier, later])
        self.assertEqual(response.context["page"], "main")

    def test_leden_lists_all_people_in_latest_order(self):
        later = self.create_person("Later", latest=timezone.now() - timedelta(days=1))
        earlier = self.create_person(
            "Earlier", latest=timezone.now() - timedelta(days=5)
        )

        response = self.client.get(reverse("leden"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["object_list"]), [earlier, later])
        self.assertEqual(response.context["page"], "leden")

    def test_pages_redirect_users_without_permission(self):
        self.client.logout()
        user = get_user_model().objects.create_user(
            username="unprivileged", password="password"
        )
        self.client.force_login(user)

        response = self.client.get(reverse("main"))

        self.assertEqual(response.status_code, 403)

    def test_login_redirects_to_identity_provider_and_saves_pkce_state(self):
        oauth = MagicMock()
        oauth.authorization_url.return_value = (
            "https://idp.example/authorize",
            "state",
        )
        oauth._code_verifier = "verifier"  # pylint: disable=protected-access

        with patch("corvee.src.views.OAuth2Session", return_value=oauth):
            response = self.client.get(reverse("login"))

        self.assertRedirects(
            response,
            "https://idp.example/authorize",
            fetch_redirect_response=False,
        )
        self.assertEqual(self.client.session["oauth_state"], "state")
        self.assertEqual(self.client.session["code_verifier"], "verifier")

    def test_login_callback_rejects_token_exchange_errors(self):
        oauth = MagicMock()
        oauth.fetch_token.side_effect = ValueError("bad authorization response")
        self._set_oauth_session()

        with patch("corvee.src.views.OAuth2Session", return_value=oauth):
            response = self.client.get("/oauth/?code=invalid&state=state")

        self.assertEqual(response.status_code, 403)

    def test_login_callback_rejects_missing_oauth_session_values(self):
        for missing_key, session_key in (
            ("oauth_state", "code_verifier"),
            ("code_verifier", "oauth_state"),
        ):
            with self.subTest(missing_key=missing_key):
                session = self.client.session
                session.clear()
                session[session_key] = "saved-value"
                session.save()

                with patch("corvee.src.views.OAuth2Session") as oauth_session:
                    response = self.client.get("/oauth/?code=valid&state=state")

                self.assertEqual(response.status_code, 403)
                oauth_session.assert_not_called()

    @override_settings(IDP_REQUIRED_ROLES=["begeleider"])
    def test_role_check_matches_exact_comma_delimited_roles(self):
        self.assertTrue(has_required_role("lid, begeleider"))
        self.assertFalse(has_required_role("assistent-begeleider"))

    def test_login_callback_creates_user_and_redirects(self):
        oauth = MagicMock()
        oauth.fetch_token.return_value = {"access_token": "access-token"}
        oauth.get.return_value.json.return_value = {
            "id": "123",
            "firstName": "New",
            "lastName": "Member",
            "accountType": settings.IDP_REQUIRED_ROLES[0],
        }
        self._set_oauth_session()

        with patch("corvee.src.views.OAuth2Session", return_value=oauth):
            response = self.client.get("/oauth/?code=valid&state=state")

        self.assertRedirects(
            response, settings.LOGIN_REDIRECT_URL, fetch_redirect_response=False
        )
        user = get_user_model().objects.get(username="idp-123")
        self.assertEqual(user.first_name, "New")
        self.assertFalse(user.has_usable_password())
        self.assertFalse(user.is_superuser)
        self.assertTrue(user.has_perm("src.view_persoon"))
        self.assertEqual(self.client.get(reverse("main")).status_code, 200)

    @override_settings(IDP_REQUIRED_ROLES=["leader"])
    def test_login_callback_rejects_role_without_creating_user(self):
        oauth = MagicMock()
        oauth.fetch_token.return_value = {"access_token": "access-token"}
        oauth.get.return_value.json.return_value = {
            "id": "guest",
            "firstName": "Guest",
            "lastName": "Member",
            "accountType": "member",
        }
        self._set_oauth_session()

        with patch("corvee.src.views.OAuth2Session", return_value=oauth):
            response = self.client.get("/oauth/?code=valid&state=state")

        self.assertEqual(response.status_code, 403)
        self.assertFalse(get_user_model().objects.filter(username="idp-guest").exists())

    @override_settings(IDP_REQUIRED_ROLES=["leader"])
    def test_login_callback_does_not_allow_staff_to_skip_role_check(self):
        get_user_model().objects.create_user(
            username="idp-guest", password="password", is_staff=True
        )
        oauth = MagicMock()
        oauth.fetch_token.return_value = {"access_token": "access-token"}
        oauth.get.return_value.json.return_value = {
            "id": "guest",
            "firstName": "Guest",
            "lastName": "Member",
            "accountType": "member",
        }
        self._set_oauth_session()

        with patch("corvee.src.views.OAuth2Session", return_value=oauth):
            response = self.client.get("/oauth/?code=valid&state=state")

        self.assertEqual(response.status_code, 403)

    def test_html_actions_update_people_and_write_audit_logs(self):
        actions = (
            ("acknowledge", "acknowledged"),
            ("insufficient", "insufficient"),
            ("punishment", "punishment"),
            ("absent", "absent"),
        )

        for endpoint, audit_action in actions:
            with self.subTest(endpoint=endpoint):
                old_latest = timezone.now() - timedelta(days=60)
                person = self.create_person(
                    endpoint,
                    selected=True,
                    latest=old_latest,
                )
                if endpoint == "absent":
                    with patch("corvee.src.utils.Corvee.renew_list"):
                        response = self.client.post(
                            reverse(endpoint, kwargs={"pk": person.pk})
                        )
                else:
                    response = self.client.post(
                        reverse(endpoint, kwargs={"pk": person.pk})
                    )

                self.assertRedirects(
                    response, reverse("main"), fetch_redirect_response=False
                )
                person.refresh_from_db()
                self.assertFalse(person.selected)
                self.assertEqual(
                    AuditLog.objects.get(first_name=endpoint).action, audit_action
                )
                if endpoint == "acknowledge":
                    self.assertGreater(person.latest, old_latest)
                elif endpoint == "punishment":
                    self.assertEqual(
                        timezone.localtime(person.latest).date(), date(1900, 1, 1)
                    )
                elif endpoint == "absent":
                    self.assertTrue(person.absent)

    def test_html_actions_return_404_for_unknown_people(self):
        for endpoint in ("acknowledge", "insufficient", "punishment", "absent"):
            with self.subTest(endpoint=endpoint):
                response = self.client.post(reverse(endpoint, args=[999999]))

                self.assertEqual(response.status_code, 404)

    def test_html_actions_reject_get_requests_without_mutating_data(self):
        actions = ("acknowledge", "insufficient", "punishment", "absent")
        people = {
            endpoint: self.create_person(
                endpoint, selected=True, latest=timezone.now() - timedelta(days=60)
            )
            for endpoint in actions
        }

        with patch("corvee.src.views.Corvee.renew_list") as renew_list:
            for endpoint in (*actions, "renew"):
                with self.subTest(endpoint=endpoint):
                    args = [] if endpoint == "renew" else [people[endpoint].pk]
                    response = self.client.get(reverse(endpoint, args=args))

                    self.assertEqual(response.status_code, 405)

        renew_list.assert_not_called()
        self.assertEqual(AuditLog.objects.count(), 0)
        for person in people.values():
            person.refresh_from_db()
            self.assertTrue(person.selected)
            self.assertFalse(person.absent)

    def test_html_actions_require_csrf_token(self):
        person = self.create_person("Member", selected=True)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.user)

        response = csrf_client.get(reverse("main"))
        self.assertEqual(response.status_code, 200)
        csrf_token = csrf_client.cookies["csrftoken"].value

        response = csrf_client.post(reverse("acknowledge", args=[person.pk]))
        self.assertEqual(response.status_code, 403)

        response = csrf_client.post(
            reverse("acknowledge", args=[person.pk]),
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertRedirects(response, reverse("main"), fetch_redirect_response=False)
        person.refresh_from_db()
        self.assertFalse(person.selected)

    def test_renew_redirects_and_renews_selection(self):
        with patch("corvee.src.views.Corvee.renew_list") as renew_list:
            response = self.client.post(reverse("renew"))

        self.assertRedirects(response, reverse("main"), fetch_redirect_response=False)
        renew_list.assert_called_once_with()

    def test_logoff_ends_session(self):
        response = self.client.get(reverse("logoff"))

        self.assertEqual(response.status_code, 405)
        self.assertIn("_auth_user_id", self.client.session)

        response = self.client.post(reverse("logoff"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, "Uitgelogd".encode())
        self.assertNotIn("_auth_user_id", self.client.session)


class ApiTests(TestCase):  # pylint: disable=too-many-public-methods
    def setUp(self):
        self.api_user = get_user_model().objects.create_user(
            username="idp-api-user",
            password="password",
            first_name="API",
            last_name="Tester",
            is_staff=True,
        )

    def create_person(self, first_name, **kwargs):
        kwargs.setdefault("last_name", "Member")
        kwargs.setdefault("latest", timezone.now())
        return Persoon.objects.create(
            first_name=first_name,
            **kwargs,
        )

    def authenticated_get(self, endpoint, args=None, claims=None, omit_claims=()):
        token_claims = {
            "corvee": True,
            "sub": "api-user",
            "given_name": "API",
            "family_name": "Tester",
            "account_type": settings.IDP_REQUIRED_ROLES[0],
            "iss": "https://idp.example/",
            "aud": getattr(settings, "IDP_JWT_AUDIENCE", settings.IDP_CLIENT_ID),
            "exp": int(timezone.now().timestamp()) + 60,
        }
        token_claims.update(claims or {})
        for claim in omit_claims:
            token_claims.pop(claim, None)
        test_signing_key = "test-signing-key-that-is-at-least-32-bytes"
        token = jwt.encode(token_claims, test_signing_key, algorithm="HS256")
        jwks_client = MagicMock()
        jwks_client.get_signing_key_from_jwt.return_value.key = test_signing_key

        with (
            patch(
                "corvee.src.mixins.get_openid_configuration",
                return_value={
                    "id_token_signing_alg_values_supported": ["HS256"],
                    "issuer": "https://idp.example/",
                },
            ),
            patch("corvee.src.mixins.get_jwks_client", return_value=jwks_client),
        ):
            return self.client.get(
                reverse(endpoint, args=args),
                HTTP_AUTHORIZATION=f"Bearer {token}",
            )

    def test_selected_api_requires_static_bearer_token(self):
        response = self.client.get(
            reverse("selected_api"), HTTP_AUTHORIZATION="Bearer wrong-token"
        )

        self.assertEqual(response.status_code, 401)

    @override_settings(API_TOKEN="CaseSensitiveToken")
    def test_selected_api_accepts_lowercase_bearer_scheme(self):
        response = self.client.get(
            reverse("selected_api"),
            HTTP_AUTHORIZATION="bearer CaseSensitiveToken",
        )

        self.assertEqual(response.status_code, 200)

    @override_settings(API_TOKEN="CaseSensitiveToken")
    def test_selected_api_rejects_static_bearer_token_with_wrong_case(self):
        response = self.client.get(
            reverse("selected_api"),
            HTTP_AUTHORIZATION="Bearer casesensitivetoken",
        )

        self.assertEqual(response.status_code, 401)

    @override_settings(API_TOKEN="")
    def test_selected_api_rejects_request_when_static_token_is_empty(self):
        response = self.client.get(
            reverse("selected_api"), HTTP_AUTHORIZATION="Bearer "
        )

        self.assertEqual(response.status_code, 401)

    def test_selected_api_returns_selected_and_present_names(self):
        self.create_person("Selected", last_name="Example", selected=True)
        self.create_person("Absent", last_name="Member", absent=True)

        response = self.client.get(
            reverse("selected_api"),
            HTTP_AUTHORIZATION=f"Bearer {settings.API_TOKEN}",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {"selected": ["Selected E."], "present": ["Selected E."]},
        )

    def test_jwt_api_rejects_missing_token(self):
        response = self.client.get(reverse("status_api"))

        self.assertEqual(response.status_code, 403)

    def test_jwt_api_rejects_query_string_token(self):
        response = self.client.get(
            reverse("status_api"), {"access_token": "test-token"}
        )

        self.assertEqual(response.status_code, 403)

    def test_jwt_api_rejects_wrong_issuer(self):
        response = self.authenticated_get(
            "status_api", claims={"iss": "https://attacker.example/"}
        )

        self.assertEqual(response.status_code, 403)

    def test_jwt_api_rejects_wrong_audience(self):
        response = self.authenticated_get(
            "status_api", claims={"aud": "another-client"}
        )

        self.assertEqual(response.status_code, 403)

    def test_jwt_api_uses_configured_api_audience(self):
        with override_settings(IDP_JWT_AUDIENCE="corvee-api"):
            response = self.authenticated_get("status_api")

        self.assertEqual(response.status_code, 200)

    def test_jwt_api_uses_configured_api_audience_list(self):
        with override_settings(IDP_JWT_AUDIENCE=["corvee-api", "another-audience"]):
            response = self.authenticated_get(
                "status_api", claims={"aud": "corvee-api"}
            )

        self.assertEqual(response.status_code, 200)

    def test_jwt_api_rejects_missing_issuer_or_audience(self):
        for claim in ("iss", "aud"):
            with self.subTest(claim=claim):
                response = self.authenticated_get("status_api", omit_claims=(claim,))

                self.assertEqual(response.status_code, 403)

    def test_jwt_api_rejects_missing_expiration(self):
        response = self.authenticated_get("status_api", omit_claims=("exp",))

        self.assertEqual(response.status_code, 403)

    def test_jwt_api_rejects_expired_token(self):
        response = self.authenticated_get(
            "status_api", claims={"exp": int(timezone.now().timestamp()) - 60}
        )

        self.assertEqual(response.status_code, 403)

    def test_jwt_api_rejects_missing_subject(self):
        response = self.authenticated_get("status_api", omit_claims=("sub",))

        self.assertEqual(response.status_code, 403)

    def test_jwt_api_rejects_false_corvee_claim(self):
        response = self.authenticated_get("status_api", claims={"corvee": False})

        self.assertEqual(response.status_code, 403)

    @override_settings(IDP_REQUIRED_ROLES=["leader"])
    def test_jwt_api_rejects_user_without_required_role(self):
        response = self.authenticated_get(
            "status_api", claims={"sub": "guest", "account_type": "member"}
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(get_user_model().objects.filter(username="idp-guest").exists())

    @override_settings(IDP_REQUIRED_ROLES=["leader"])
    def test_jwt_api_does_not_allow_staff_to_skip_role_check(self):
        get_user_model().objects.create_user(
            username="idp-guest", password="password", is_staff=True
        )

        response = self.authenticated_get(
            "status_api", claims={"sub": "guest", "account_type": "member"}
        )

        self.assertEqual(response.status_code, 403)

    def test_jwt_api_creates_non_superuser_with_view_permission(self):
        response = self.authenticated_get("status_api")

        self.assertEqual(response.status_code, 200)
        user = get_user_model().objects.get(username="idp-api-user")
        self.assertFalse(user.is_superuser)
        self.assertTrue(user.has_perm("src.view_persoon"))

    def test_status_api_reports_non_corvee_day(self):
        with (
            patch("corvee.src.api.timezone.localdate", return_value=date(2026, 12, 7)),
            patch("corvee.src.api.Corvee.get_pod", return_value="m"),
        ):
            response = self.authenticated_get("status_api")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(), {"ok": False, "error": "Vandaag is er geen corvee"}
        )

    def test_status_api_returns_friday_selection_and_pod(self):
        person = self.create_person("Selected", selected=True)

        with (
            patch("corvee.src.api.timezone.localdate", return_value=date(2026, 12, 4)),
            patch("corvee.src.api.Corvee.get_pod", return_value="e"),
        ):
            response = self.authenticated_get("status_api")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["day"], "fri")
        self.assertEqual(response.json()["pod"], "e")
        self.assertEqual([row["id"] for row in response.json()["current"]], [person.pk])

    def test_api_mutations_update_people_and_write_audit_logs(self):
        actions = (
            ("acknowledge_api", "acknowledged"),
            ("insufficient_api", "insufficient"),
            ("punishment_api", "punishment"),
            ("absent_api", "absent"),
        )

        for endpoint, audit_action in actions:
            with self.subTest(endpoint=endpoint):
                old_latest = timezone.now() - timedelta(days=60)
                person = self.create_person(
                    endpoint,
                    selected=True,
                    latest=old_latest,
                )
                if endpoint == "absent_api":
                    with patch("corvee.src.utils.Corvee.renew_list") as renew_list:
                        response = self.authenticated_get(endpoint, args=[person.pk])
                    renew_list.assert_called_once_with(requery_present_members=False)
                else:
                    response = self.authenticated_get(endpoint, args=[person.pk])

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {"ok": True})
                person.refresh_from_db()
                self.assertFalse(person.selected)
                self.assertEqual(
                    AuditLog.objects.get(first_name=endpoint).action, audit_action
                )
                if endpoint == "acknowledge_api":
                    self.assertGreater(person.latest, old_latest)
                elif endpoint == "punishment_api":
                    self.assertEqual(
                        timezone.localtime(person.latest).date(), date(1900, 1, 1)
                    )
                elif endpoint == "absent_api":
                    self.assertTrue(person.absent)

    def test_api_actions_return_404_for_unknown_people(self):
        for endpoint in (
            "acknowledge_api",
            "insufficient_api",
            "punishment_api",
            "absent_api",
        ):
            with self.subTest(endpoint=endpoint):
                response = self.authenticated_get(endpoint, args=[999999])

                self.assertEqual(response.status_code, 404)

    def test_renew_api_calls_renewal_and_returns_success(self):
        with patch("corvee.src.api.Corvee.renew_list") as renew_list:
            response = self.authenticated_get("renew_api")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True})
        renew_list.assert_called_once_with()
