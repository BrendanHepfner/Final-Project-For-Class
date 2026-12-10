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


class SignUpLocationTests(TestCase):
    """R4: the default job location at signup."""

    def signup(self, **extra):
        return self.client.post(reverse("signup"), {
            "username": "monte",
            "first_name": "Monte",
            "last_name": "Bear",
            "date_of_birth": "2000-01-01",
            "email": "monte@umontana.edu",
            "password1": "Testpass-1234",
            "password2": "Testpass-1234",
            **extra,
        })

    def test_saves_tidied_location_and_weight_when_given_at_signup(self):
        # Act
        self.signup(default_location=" Missoula,  MT ", location_weight="low")

        # Assert
        user = get_user_model().objects.get(username="monte")
        self.assertEqual((user.default_location, user.location_weight), ("Missoula, MT", "low"))

    def test_uses_no_location_and_top_priority_when_both_are_left_out(self):
        # Act
        response = self.signup()

        # Assert
        self.assertRedirects(response, reverse("login"))
        user = get_user_model().objects.get(username="monte")
        self.assertEqual((user.default_location, user.location_weight), ("", "high"))

    def test_creates_no_account_when_weight_is_invalid(self):
        # Act
        response = self.signup(default_location="Missoula, MT", location_weight="max")

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertFalse(get_user_model().objects.filter(username="monte").exists())

    def test_shows_location_fields_when_signup_page_opens(self):
        # Act
        response = self.client.get(reverse("signup"))

        # Assert
        self.assertContains(response, "Where you want to work")
        self.assertContains(response, 'name="default_location"')
        self.assertContains(response, 'name="location_weight"')
