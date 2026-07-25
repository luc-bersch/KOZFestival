from functools import wraps
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied


def role_required(attribute):
    def decorator(view):
        @login_required
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if (
                not request.user.is_active_operator
                or not getattr(request.user, attribute, False)
            ):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapped

    return decorator


volunteer_required = role_required("is_volunteer")
controller_required = role_required("is_controller")
admin_required = role_required("is_admin")

