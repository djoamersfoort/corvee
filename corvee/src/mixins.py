import hmac

import jwt
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.auth.mixins import UserPassesTestMixin
from django.http import HttpResponse, HttpResponseForbidden
from django.views import View

from corvee.src.utils import get_access_token, get_openid_configuration, get_jwks_client


def has_required_role(account_type):
    if not isinstance(account_type, str):
        return False
    account_roles = {role.strip() for role in account_type.split(",")}
    return any(
        required_role in account_roles for required_role in settings.IDP_REQUIRED_ROLES
    )


def grant_persoon_view_permission(user):
    permission = Permission.objects.get(
        content_type__app_label="src", codename="view_persoon"
    )
    user.user_permissions.add(permission)


class PermissionRequiredMixin(UserPassesTestMixin):
    required_permission = "src.view_persoon"

    def check_user(self, user):
        if (
            user.is_authenticated
            and user.has_perm(self.required_permission)
            and user.is_active
        ):
            return True
        return False

    def test_func(self):
        return self.check_user(self.request.user)


class TokenRequiredMixin(View):
    def dispatch(self, request, *args, **kwargs):
        authorization_parts = request.headers.get("Authorization", "").split()

        if (
            settings.API_TOKEN
            and len(authorization_parts) == 2
            and authorization_parts[0].lower() == "bearer"
            and hmac.compare_digest(authorization_parts[1], settings.API_TOKEN)
        ):
            return super().dispatch(request, *args, **kwargs)

        return HttpResponse("401 JOCH!", status=401, content_type="text/plain")


class AuthenticatedMixin:
    def dispatch(self, request, *args, **kwargs):
        token = get_access_token(request)
        if not token:
            return HttpResponseForbidden()

        openid_configuration = get_openid_configuration()
        jwks_client = get_jwks_client()
        try:
            signing_key = jwks_client.get_signing_key_from_jwt(token)
            decoded_jwt = jwt.decode(
                token,
                key=signing_key.key,
                algorithms=openid_configuration[
                    "id_token_signing_alg_values_supported"
                ],
                audience=getattr(settings, "IDP_JWT_AUDIENCE", settings.IDP_CLIENT_ID),
                issuer=openid_configuration["issuer"],
                options={
                    "require": [
                        "exp",
                        "sub",
                        "iss",
                        "aud",
                        "given_name",
                        "family_name",
                        "account_type",
                        "corvee",
                    ]
                },
            )
        except (jwt.PyJWTError, KeyError, TypeError, ValueError):
            return HttpResponseForbidden()

        valid_identity_claims = (
            decoded_jwt.get("corvee") is True
            and isinstance(decoded_jwt.get("sub"), str)
            and bool(decoded_jwt.get("sub"))
            and all(
                isinstance(decoded_jwt.get(claim), str)
                for claim in ("given_name", "family_name", "account_type")
            )
        )
        if not valid_identity_claims:
            return HttpResponseForbidden()

        if not has_required_role(decoded_jwt["account_type"]):
            return HttpResponseForbidden()

        username = f"idp-{decoded_jwt['sub']}"
        user_model = get_user_model()
        try:
            user = user_model.objects.get(username=username)
        except user_model.DoesNotExist:
            user = user_model(username=username)
            user.set_unusable_password()
            user.first_name = decoded_jwt["given_name"]
            user.last_name = decoded_jwt["family_name"]
            user.save()

        if user.is_superuser:
            user.is_superuser = False
            user.save(update_fields=["is_superuser"])

        grant_persoon_view_permission(user)

        request.user = user

        return super().dispatch(request, *args, **kwargs)
