from functools import wraps

from django.contrib import messages
from django.shortcuts import redirect

from accounts.models import EmployeeRole


def get_user_role(user):
    if not user.is_authenticated:
        return None
    if not hasattr(user, "profile"):
        return None
    return user.profile.role


def has_role(user, *roles):
    return get_user_role(user) in roles


def is_manager_of(manager_user, employee_user):
    if not hasattr(employee_user, "profile"):
        return False
    return employee_user.profile.manager_id == manager_user.id


def role_required(*roles):
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if not has_role(request.user, *roles):
                messages.error(request, "You do not have permission to access this page.")
                return redirect("dashboard")
            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator


def manager_team_required(get_employee_callable):
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            employee = get_employee_callable(request, *args, **kwargs)
            if has_role(request.user, EmployeeRole.HR):
                return view_func(request, *args, **kwargs)
            if not has_role(request.user, EmployeeRole.MANAGER) or not is_manager_of(request.user, employee):
                messages.error(request, "You can only manage your team members.")
                return redirect("dashboard")
            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator
