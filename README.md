# Payroll Support Web Application (Django)

Internal payroll support system for:
- Overtime tracking (auto-calculated)
- Expense claims
- Petty cash claims
- 2-level approvals (Manager then HR)
- Manager-proposed overtime rates with HR approval
- Monthly payroll summary and CSV export
- Department-based HR payroll workspace with employee drill-down
- Payroll deductions and net-pay calculation for Dolphin export

## Stack
- Django 6
- PostgreSQL (default)
- Bootstrap 5
- File uploads for receipts

## Quick Start
1. Install dependencies:
   ```powershell
   pip install -r requirements.txt
   ```
2. Configure environment:
   - `.env` is already included for local dev defaults.
   - If needed, copy from template and edit:
   ```powershell
   Copy-Item .env.example .env
   ```
3. Run migrations:
   ```powershell
   python manage.py migrate
   ```
4. Create admin user:
   ```powershell
   python manage.py createsuperuser
   ```
5. Start server:
   ```powershell
   python manage.py runserver
   ```

## Role-Based Sign Up and Login
- Login page now requires role selection (`Employee`, `Manager`, `HR`).
- Employee sign-up page:
  - `/signup/employee/` (requires manager selection from dropdown)
  - `ID card number` is mandatory during signup.
- Manager/HR account onboarding:
  - Public manager/hr signup is blocked.
  - HR onboarding is superuser-only via `/onboarding/hr/` (manual or CSV).
  - New HR users are created with unusable passwords and receive email links to set password.
- A user can only log in using the role assigned on their profile.

## Password Setup + Change
- Invitation link route: `/set-password/<uidb64>/<token>/`
- Logged-in users can change password at `/password/change/`
- Email defaults to console backend in development; configure SMTP in `.env` for real delivery.

## Bulk Employee Import (CSV)
Use CSV import for onboarding large teams:
```powershell
python manage.py import_employees_csv --file employee_import_template.csv --default-password "Welcome123!"
```

Dry-run validation (no data saved):
```powershell
python manage.py import_employees_csv --file employee_import_template.csv --dry-run
```

Update existing records by matching `id_card_number`:
```powershell
python manage.py import_employees_csv --file employee_import_template.csv --update-existing
```

Required CSV columns:
- `id_card_number`
- `first_name` + `last_name` (or `full_name`)
- `department`

Important optional CSV columns:
- `role` (`EMPLOYEE`, `MANAGER`, `HR`)
- `manager_id_card` (required for `EMPLOYEE` rows)
- `username`
- `email`
- `phone_number`
- `job_title`
- `date_joined_company` (`YYYY-MM-DD`)
- `is_active_employee` (`yes/no`)
- `basic_salary` (monthly base salary, numeric)

Template file:
- `employee_import_template.csv`

UI import (HR role):
- Open `Reports -> Employee CSV Import` or `/reports/employee-import/`
- Upload CSV, choose `dry run` first, then run final import.
- This page accepts only `EMPLOYEE` and `MANAGER` roles.

Superuser HR onboarding:
- Open `/onboarding/hr/`
- Create HR manually or upload HR-only CSV.
- New HR users receive password setup emails and can log in after setting password.

Superuser Manager onboarding:
- Open `/onboarding/manager/`
- Create managers manually or upload manager-only CSV.
- New managers receive password setup emails and can log in after setting password.

## Local SQLite Mode (for quick development)
Set `USE_SQLITE=1` in `.env` (default in the provided file), then run migrate/runserver as normal.

## Role Setup
- User profiles are auto-created when users are created.
- Update profile role/manager in Django Admin:
  - `EmployeeProfile.role`: `EMPLOYEE` / `MANAGER` / `HR`
  - Assign `manager` for employee users.

## Modules
- `accounts`: login, dashboard, role management helpers
- `overtime`: overtime entries, rate proposals, holiday config, approval logs
- `claims`: expense + petty cash claims, approval logs
- `reports`: HR payroll workspace, deductions, monthly summary + CSV export

## HR Payroll Workspace
- Open `Payroll Workspace` from HR dashboard or `/reports/monthly-summary/`.
- View payroll by department first, then click an employee for full breakdown.
- Use search filters (`employee`, `ID card`, `manager`) for large datasets.
- Employee breakdown page shows:
  - basic salary
  - manager-approved overtime totals and HR-approved/contested totals (no daily overtime rows)
  - approved claims included in payroll
  - deductions for the selected month
  - manager trail for claims
- Add deductions via UI:
  - `/reports/deductions/new/`
  - linked from workspace and employee breakdown

Net payroll formula:
- `Net Payable = Basic Salary + Approved Overtime Amount + Approved Expense + Approved Petty Cash - Deductions`

## Business Rule Coverage
- Payroll period support:
  - Main payroll cycle is `21st -> 20th` of next month.
  - Employee timesheet page supports monthly or weekly submission within that period.
- Weekday overtime:
  - End time `<= 5:00 PM` => `0` hours
  - End time `> 5:00 PM` => first hour fixed + remaining additional
- Weekend/public holiday overtime:
  - Auto `12` hours
- HR-configurable public holidays
- Overtime pay:
  - `calculated_hours * approved_hourly_rate`
  - Rate frozen on HR-approved overtime record (`approved_rate_used`)

## Workflow States
- `DRAFT -> SUBMITTED -> MANAGER_APPROVED/REJECTED -> HR_APPROVED/REJECTED -> PAID`
- Approval logs store actor, action, timestamp, and comment.

Overtime HR flow (simplified):
- `Submitted -> Manager Approved -> HR Approved`
- Optional exception path:
  - `Submitted -> Manager Approved -> HR Contested (reason required)`
  - contest is applied by HR to selected employee/month totals in the HR overtime queue

## Validation
```powershell
$env:USE_SQLITE='1'
python manage.py check
python manage.py migrate
python manage.py test overtime
```
