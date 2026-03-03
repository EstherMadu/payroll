from django.urls import path

from reports import views

app_name = "reports"

urlpatterns = [
    path("monthly-summary/", views.monthly_summary, name="monthly_summary"),
    path("monthly-summary/employee/<int:employee_id>/", views.payroll_employee_detail, name="employee_detail"),
    path("deductions/new/", views.payroll_deduction_create, name="deduction_create"),
    path("export/csv/", views.export_payroll_csv, name="export_csv"),
    path("export/sites/csv/", views.export_site_list_csv, name="export_sites_csv"),
    path("export/departments/csv/", views.export_department_list_csv, name="export_departments_csv"),
    path("employee-import/", views.employee_import_view, name="employee_import"),
]
