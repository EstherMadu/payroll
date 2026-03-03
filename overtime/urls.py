from django.urls import path

from overtime import views

app_name = "overtime"

urlpatterns = [
    path("", views.overtime_list, name="list"),
    path("timesheet/", views.overtime_timesheet, name="timesheet"),
    path("manager/employee/<int:employee_id>/", views.overtime_manager_employee_queue, name="manager_employee_queue"),
    path("<int:pk>/", views.overtime_detail, name="detail"),
    path("new/", views.overtime_create, name="create"),
    path("<int:pk>/edit/", views.overtime_update, name="edit"),
    path("<int:pk>/appeal/", views.overtime_employee_appeal, name="employee_appeal"),
    path("<int:pk>/manager-review/", views.overtime_manager_review, name="manager_review"),
    path("<int:pk>/manager-accept/", views.overtime_manager_accept, name="manager_accept"),
    path("<int:pk>/manager-reject/", views.overtime_manager_reject, name="manager_reject"),
    path("<int:pk>/hr-review/", views.overtime_hr_review, name="hr_review"),
    path("<int:pk>/hr-accept/", views.overtime_hr_accept, name="hr_accept"),
    path("<int:pk>/hr-reject/", views.overtime_hr_reject, name="hr_reject"),
    path("hr/employee/<int:employee_id>/accept/", views.overtime_hr_accept_employee, name="hr_accept_employee"),
    path("hr/employee/<int:employee_id>/contest/", views.overtime_hr_contest_employee, name="hr_contest_employee"),
    path("<int:pk>/mark-paid/", views.overtime_mark_paid, name="mark_paid"),
    path("rates/", views.rate_list, name="rate_list"),
    path("rates/new/", views.rate_propose, name="rate_propose"),
    path("rates/review/", views.rate_review_list, name="rate_review_list"),
    path("rates/review/<int:pk>/", views.rate_review_action, name="rate_review_action"),
    path("holidays/", views.holiday_list, name="holiday_list"),
]
