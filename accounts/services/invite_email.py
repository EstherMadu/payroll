from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import send_mail
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode


def send_password_setup_email(user, request):
    uidb64 = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    path = reverse("set_password_invite", args=[uidb64, token])
    setup_url = request.build_absolute_uri(path)
    subject = "Set Your Password - HITECH Payroll"
    message = (
        f"Hello {user.get_full_name() or user.username},\n\n"
        "Your payroll account has been created.\n"
        "Please set your password using the link below:\n"
        f"{setup_url}\n\n"
        "If you did not expect this email, contact HR/admin."
    )
    send_mail(
        subject=subject,
        message=message,
        from_email=getattr(settings, "DEFAULT_FROM_EMAIL", "no-reply@hitech.local"),
        recipient_list=[user.email],
        fail_silently=False,
    )
    return setup_url
