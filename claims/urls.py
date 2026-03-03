from django.urls import path

from claims import views

app_name = "claims"

urlpatterns = [
    path("expenses/", views.expense_list, name="expense_list"),
    path("expenses/<int:pk>/", views.expense_detail, name="expense_detail"),
    path("expenses/new/", views.expense_create, name="expense_create"),
    path("expenses/<int:pk>/edit/", views.expense_update, name="expense_edit"),
    path("expenses/<int:pk>/manager-review/", views.expense_manager_review, name="expense_manager_review"),
    path("expenses/<int:pk>/hr-review/", views.expense_hr_review, name="expense_hr_review"),
    path("expenses/<int:pk>/mark-paid/", views.expense_mark_paid, name="expense_mark_paid"),
    path("petty-cash/", views.petty_cash_list, name="petty_cash_list"),
    path("petty-cash/<int:pk>/", views.petty_cash_detail, name="petty_cash_detail"),
    path("petty-cash/new/", views.petty_cash_create, name="petty_cash_create"),
    path("petty-cash/<int:pk>/edit/", views.petty_cash_update, name="petty_cash_edit"),
    path("petty-cash/<int:pk>/manager-review/", views.petty_cash_manager_review, name="petty_cash_manager_review"),
    path("petty-cash/<int:pk>/hr-review/", views.petty_cash_hr_review, name="petty_cash_hr_review"),
    path("petty-cash/<int:pk>/mark-paid/", views.petty_cash_mark_paid, name="petty_cash_mark_paid"),
]
