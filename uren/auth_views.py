from django.contrib.auth.views import LoginView, PasswordResetView

from .rate_limits import (
    LOGIN_ACCOUNT,
    LOGIN_IP,
    PUBLIC_FORM,
    account_identity,
    clear,
    enforce,
    ip_identity,
    status,
    too_many_requests,
)


class RateLimitedLoginView(LoginView):
    """Protect password verification without penalising successful shared-IP logins."""

    template_name = "registration/login.html"

    def post(self, request, *args, **kwargs):
        self._account_identity = account_identity(request.POST.get("username", ""))
        blocked, retry_after = status(LOGIN_IP, ip_identity(request))
        if not blocked:
            blocked, retry_after = status(LOGIN_ACCOUNT, self._account_identity)
        if blocked:
            return too_many_requests(request, retry_after)
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        ip_response = enforce(self.request, LOGIN_IP, ip_identity(self.request))
        account_response = enforce(
            self.request,
            LOGIN_ACCOUNT,
            getattr(
                self,
                "_account_identity",
                account_identity(self.request.POST.get("username", "")),
            ),
        )
        return ip_response or account_response or super().form_invalid(form)

    def form_valid(self, form):
        clear(
            LOGIN_ACCOUNT,
            getattr(
                self,
                "_account_identity",
                account_identity(self.request.POST.get("username", "")),
            ),
        )
        return super().form_valid(form)


class RateLimitedPasswordResetView(PasswordResetView):
    def post(self, request, *args, **kwargs):
        response = enforce(request, PUBLIC_FORM, f"ip:{ip_identity(request)}")
        if response:
            return response
        return super().post(request, *args, **kwargs)
