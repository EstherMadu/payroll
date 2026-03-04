Production launch checklist

1. Install updated dependencies
   `pip install -r requirements.txt`

2. Set production environment variables in `.env`
   Required:
   `DJANGO_DEBUG=0`
   `DJANGO_SECRET_KEY=<strong-random-secret>`
   `DJANGO_ALLOWED_HOSTS=your-domain.com,www.your-domain.com,server-ip`
   `DJANGO_CSRF_TRUSTED_ORIGINS=https://your-domain.com,https://www.your-domain.com`
   `DB_ENGINE=django.db.backends.postgresql`
   `DB_NAME=<your-db-name>`
   `DB_USER=<your-db-user>`
   `DB_PASSWORD=<your-db-password>`
   `DB_HOST=<your-db-host>`
   `DB_PORT=5432`
   `USE_SQLITE=0`

3. Apply migrations
   `python manage.py migrate`

4. Collect static files
   `python manage.py collectstatic --noinput`

5. Create or confirm the superuser
   `python manage.py createsuperuser`

6. Validate the configuration
   `python manage.py check --deploy`

7. Start the production server
   `gunicorn config.wsgi:application --bind 0.0.0.0:8000 --workers 3`

8. Put the app behind HTTPS
   Use Nginx, Apache, or a platform load balancer with TLS termination.

9. Confirm these production pages load correctly
   `/login/`
   `/`
   `/overtime/`
   `/reports/monthly-summary/`

10. Verify these core flows manually
   Employee login
   Manager approves overtime
   HR sees approved hours on dashboard
   Payroll workspace opens
   Payroll CSV export downloads

11. Back up PostgreSQL before go-live
   Take a database backup before first production use.
