from django.contrib.auth.views import (
    INTERNAL_RESET_SESSION_TOKEN, LoginView, PasswordResetConfirmView, PasswordResetView,
)

from django import forms
from django.contrib.auth.forms import AuthenticationForm

from .locking import domain_transaction
from .models import User

from .rate_limits import (
    LOGIN_ACCOUNT,
    LOGIN_ACCOUNT_TOTAL,
    LOGIN_IP,
    PUBLIC_FORM,
    account_identity,
    account_ip_identity,
    clear,
    enforce,
    ip_identity,
    status,
    too_many_requests,
)


class LoginForm(AuthenticationForm):
    """Zegt het als een account geblokkeerd is, maar alleen bij het juiste
    wachtwoord: zonder dat wachtwoord blijft het de gewone foutmelding, zodat
    niemand zo kan nagaan welke accounts bestaan."""

    def clean(self):
        try:
            return super().clean()
        except forms.ValidationError:
            username = self.cleaned_data.get("username")
            password = self.cleaned_data.get("password")
            if username and password:
                account = User.objects.filter(username__iexact=username).first()
                if (
                    account
                    and account.status == User.Status.BLOCKED
                    and account.check_password(password)
                ):
                    raise forms.ValidationError(
                        "Je account is geblokkeerd. Vraag een beheerder of bij de crewbalie wat er aan de hand is.",
                        code="blocked",
                    ) from None
            raise


class RateLimitedLoginView(LoginView):
    """Protect password verification without penalising successful shared-IP logins.

    Three counters, checked in this order: all failures from one IP address,
    failures for one account from one IP address, and all failures for one
    account. The middle one is the strict one. A stranger who keeps guessing
    someone's password therefore locks out only their own address, not the
    owner of the account (S-13).
    """

    template_name = "registration/login.html"
    form_class = LoginForm

    def _counters(self):
        username = self.request.POST.get("username", "")
        return (
            (LOGIN_IP, ip_identity(self.request)),
            (LOGIN_ACCOUNT, account_ip_identity(username, self.request)),
            (LOGIN_ACCOUNT_TOTAL, account_identity(username)),
        )

    def post(self, request, *args, **kwargs):
        for rule, identity in self._counters():
            blocked, retry_after = status(rule, identity)
            if blocked:
                return too_many_requests(request, retry_after)
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        responses = [enforce(self.request, rule, identity) for rule, identity in self._counters()]
        return next((r for r in responses if r), None) or super().form_invalid(form)

    def form_valid(self, form):
        for rule, identity in self._counters()[1:]:
            clear(rule, identity)
        return super().form_valid(form)


class RateLimitedPasswordResetView(PasswordResetView):
    # Django's eigen onderwerp ("Wachtwoordherinitialisatie voor ...") is
    # formeel en houterig; dit sjabloon zegt het in de toon van de app.
    subject_template_name = "registration/password_reset_subject.txt"

    def post(self, request, *args, **kwargs):
        response = enforce(request, PUBLIC_FORM, f"ip:{ip_identity(request)}")
        if response:
            return response
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        # De e-mail wordt zonder request-context opgebouwd; zonder dit stond
        # er "je wachtwoord voor  te wijzigen" met een gat voor de naam.
        from .models import PlatformSettings

        self.extra_email_context = {
            **(self.extra_email_context or {}),
            "platform_name": PlatformSettings.current().name,
        }
        return super().form_valid(form)


class RevokingPasswordResetConfirmView(PasswordResetConfirmView):
    """Hercontroleer de e-maillink onder dezelfde lock als beheerherstel.

    Django controleert het token bij dispatch, vóór de formulierverwerking.
    Een andere reset of toegangsintrekking kan daarna al gecommit zijn.
    User.save trekt alle losse resetgrants in dezelfde transactie in.
    """

    def form_valid(self, form):
        with domain_transaction():
            self.user = User.objects.select_for_update().get(pk=self.user.pk)
            token = self.request.session.get(INTERNAL_RESET_SESSION_TOKEN)
            if (not self.user.is_active_operator or self.user.badge_only or
                not self.token_generator.check_token(self.user, token)):
                self.validlink = False
                return self.render_to_response(self.get_context_data())
            form.user = self.user
            return super().form_valid(form)
