from django.contrib.auth import get_user_model
from django.db.models.signals import post_save
from django.dispatch import receiver

from accounts.models import EmployeeProfile, EmployeeRole

User = get_user_model()


@receiver(post_save, sender=User)
def create_profile_for_user(sender, instance, created, **kwargs):
    if not created:
        return
    EmployeeProfile.objects.create(
        user=instance,
        department="Unassigned",
        role=EmployeeRole.EMPLOYEE,
    )
