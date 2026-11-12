from django.contrib.auth.models import AbstractUser


class CustomUser(AbstractUser):
    """Behaves exactly like Django's built-in User for now.

    Using our own model from the start (Django for Beginners, ch. 9) means we
    can add student fields later, e.g. major or graduation year, without
    resetting the database.
    """

    def __str__(self):
        return self.username
