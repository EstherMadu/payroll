from django.urls import path
from django.contrib.auth import views as auth_views
from django.urls import reverse_lazy

from accounts.views import (
    dashboard_view,
    employee_signup_view,
    employee_directory_detail_view,
    employee_directory_export_csv,
    employee_directory_view,
    hr_signup_view,
    login_view,
    logout_view,
    manager_signup_view,
    my_profile_view,
    notifications_view,
    set_password_invite_view,
    superuser_hr_onboarding_view,
    superuser_manager_onboarding_view,
)

urlpatterns = [
    path("login/", login_view, name="login"),
    path("signup/employee/", employee_signup_view, name="signup_employee"),
    path("signup/manager/", manager_signup_view, name="signup_manager"),
    path("signup/hr/", hr_signup_view, name="signup_hr"),
    path("onboarding/manager/", superuser_manager_onboarding_view, name="superuser_manager_onboarding"),
    path("onboarding/hr/", superuser_hr_onboarding_view, name="superuser_hr_onboarding"),
    path("employees/", employee_directory_view, name="employee_directory"),
    path("employees/export/csv/", employee_directory_export_csv, name="employee_directory_export_csv"),
    path("employees/<int:user_id>/", employee_directory_detail_view, name="employee_directory_detail"),
    path("my-profile/", my_profile_view, name="my_profile"),
    path("notifications/", notifications_view, name="notifications"),
    path("set-password/<uidb64>/<token>/", set_password_invite_view, name="set_password_invite"),
    path(
        "password/change/",
        auth_views.PasswordChangeView.as_view(
            template_name="accounts/password_change.html",
            success_url=reverse_lazy("password_change_done"),
        ),
        name="password_change",
    ),
    path(
        "password/change/done/",
        auth_views.PasswordChangeDoneView.as_view(template_name="accounts/password_change_done.html"),
        name="password_change_done",
    ),
    path("logout/", logout_view, name="logout"),
    path("", dashboard_view, name="dashboard"),
]
