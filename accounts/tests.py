from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


class UsersManagersTests(TestCase):
    def test_create_user(self):
        User = get_user_model()
        user = User.objects.create_user(
            username="testuser",
            email="testuser@example.com",
            password="testpass1234",
        )
        self.assertEqual(user.username, "testuser")
        self.assertEqual(user.email, "testuser@example.com")
        self.assertTrue(user.is_active)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)

    def test_create_superuser(self):
        User = get_user_model()
        admin_user = User.objects.create_superuser(
            username="testsuperuser",
            email="testsuperuser@example.com",
            password="testpass1234",
        )
        self.assertEqual(admin_user.username, "testsuperuser")
        self.assertTrue(admin_user.is_active)
        self.assertTrue(admin_user.is_staff)
        self.assertTrue(admin_user.is_superuser)


class SignUpPageTests(TestCase):
    def test_signup_page_loads(self):
        response = self.client.get(reverse("signup"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "registration/signup.html")

    def test_signup_creates_user(self):
        response = self.client.post(
            reverse("signup"),
            {
                "username": "griz",
                "first_name": "Griz",
                "last_name": "Bear",
                "date_of_birth": "2000-01-01",
                "email": "griz@umontana.edu",
                "password1": "Testpass-1234",
                "password2": "Testpass-1234",
            },
        )
        self.assertRedirects(response, reverse("login"))
        self.assertTrue(get_user_model().objects.filter(username="griz").exists())


class PasswordRuleTests(TestCase):
    def signup(self, password):
        return self.client.post(reverse("signup"), {
            "username": "griz", "first_name": "Griz", "last_name": "Bear",
            "date_of_birth": "2000-01-01", "email": "griz@umontana.edu",
            "password1": password, "password2": password,
        })

    def test_weak_passwords_are_refused(self):
        for password, missing in [
            ("Ab1!", "at least 8 characters"),
            ("montana-406", "one capital letter"),
            ("Montana-State", "one number"),
            ("Montana406", "one symbol"),
        ]:
            self.assertContains(self.signup(password), f"Your password needs: {missing}")
        self.assertFalse(get_user_model().objects.exists())

    def test_strong_password_is_accepted(self):
        self.assertRedirects(self.signup("Glacier-406"), reverse("login"))

    def test_signup_page_lists_the_rules(self):
        r = self.client.get(reverse("signup"))
        for rule in ("At least 8 characters", "One capital letter", "One number", "One symbol"):
            self.assertContains(r, rule)

