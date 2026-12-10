from unittest import mock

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



class SettingsPageTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="monte", password="Glacier-406", first_name="Monte", last_name="Bear", email="m@example.com")
        self.client.force_login(self.user)
        # Opening the search page must not start a real job download during tests.
        patcher = mock.patch("jobfinder.scraper.refresh_in_background_if_stale", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def reload(self):
        self.user.refresh_from_db()
        return self.user

    def test_needs_login(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("settings")).status_code, 302)

    def test_page_has_every_setting(self):
        r = self.client.get(reverse("settings"))
        for name in ("Appearance", "Text size", "Home location", "Default filters",
                     "Company sites", "Password", "Delete account"):
            self.assertContains(r, name)

    def test_menu_has_settings_and_no_saved_jobs(self):
        html = self.client.get(reverse("settings")).content.decode()
        menu = html[html.index('class="dropdown-menu dropdown-menu-end"'):html.index("Log out")]
        self.assertIn(">Settings</a>", menu)
        self.assertIn(">My Information</a>", menu)
        self.assertNotIn("Saved Jobs", menu)

    def test_theme_follows_system_until_changed(self):
        r = self.client.get(reverse("settings"))
        self.assertContains(r, 'data-theme="system"')
        self.client.post(reverse("save_appearance"), {"theme": "dark"})
        r = self.client.get(reverse("settings"))
        self.assertContains(r, 'data-theme="dark" data-bs-theme="dark"')
        self.client.post(reverse("save_appearance"), {"theme": "purple"})  # not a choice
        self.assertEqual(self.reload().theme, "dark")
        self.client.logout()
        self.assertContains(self.client.get(reverse("login")), 'data-theme="system"')

    def test_text_size(self):
        self.client.post(reverse("save_appearance"), {"text_size": "larger"})
        self.assertContains(self.client.get(reverse("settings")), 'data-text-size="larger"')

    def test_default_filters_apply_to_new_searches_only(self):
        self.client.post(reverse("save_default_filters"), {"job_types": ["internship"], "arrangements": ["remote"]})
        self.assertEqual(self.reload().default_job_types, ["internship"])
        search = reverse("jobfinder:search_jobs")
        cleaned = self.client.get(search).context["form"].cleaned_data
        self.assertEqual((cleaned["job_type"], cleaned["arrangement"]), (["internship"], ["remote"]))
        cleaned = self.client.get(search, {"sort": "newest"}).context["form"].cleaned_data  # filters unticked
        self.assertEqual((cleaned["job_type"], cleaned["arrangement"]), ([], []))

    def test_change_password(self):
        url = reverse("change_password")
        r = self.client.post(url, {"old_password": "Glacier-406", "new_password1": "weak", "new_password2": "weak"})
        self.assertContains(r, "Your password needs")
        self.client.post(url, {"old_password": "Glacier-406", "new_password1": "Summit-9021",
                               "new_password2": "Summit-9021"})
        self.assertTrue(self.reload().check_password("Summit-9021"))
        self.assertEqual(self.client.get(reverse("settings")).status_code, 200)  # still logged in

    def test_delete_account_needs_the_password(self):
        r = self.client.post(reverse("delete_account"), {"password": "wrong"})
        self.assertContains(r, "password isn&#x27;t right")
        self.assertTrue(get_user_model().objects.filter(username="monte").exists())
        r = self.client.post(reverse("delete_account"), {"password": "Glacier-406"})
        self.assertRedirects(r, reverse("jobfinder:home"))
        self.assertFalse(get_user_model().objects.filter(username="monte").exists())

    def test_edit_name_and_email_on_my_information(self):
        page = reverse("jobfinder:user_information")
        r = self.client.get(page)
        self.assertContains(r, "Edit name &amp; email")
        self.assertNotContains(r, "Company career sites")
        self.assertNotContains(r, "Home location")
        r = self.client.post(reverse("edit_profile"),
                             {"first_name": "Montana", "last_name": "Grizzly", "email": "new@example.com"})
        self.assertRedirects(r, page)
        self.assertEqual((self.reload().first_name, self.user.email), ("Montana", "new@example.com"))
        r = self.client.post(reverse("edit_profile"), {"first_name": "M", "last_name": "G", "email": "nope"})
        self.assertContains(r, "valid email")
        self.assertEqual(self.reload().email, "new@example.com")


class NavbarNameTests(TestCase):
    def test_menu_shows_the_capitalized_first_name(self):
        User = get_user_model()
        for first, username, shown in [("thomas", "tb06", "Thomas"), ("McKay", "mk", "McKay"), ("", "griz", "Griz")]:
            user = User.objects.create_user(username=username, first_name=first)
            self.assertEqual(user.display_name, shown)
            self.client.force_login(user)
            r = self.client.get(reverse("jobfinder:user_information"))
            self.assertContains(r, f'aria-label="Account menu for {shown}"')
            self.assertContains(r, f"<span>{shown} <i")



class SignUpMessageTests(TestCase):
    def test_says_the_account_was_made(self):
        r = self.client.post(reverse("signup"), {
            "username": "newperson", "first_name": "New", "last_name": "Person", "date_of_birth": "2000-01-01",
            "email": "new@example.com", "password1": "Glacier-406", "password2": "Glacier-406",
        }, follow=True)
        self.assertContains(r, "Account created. Log in to get started.")
        self.assertNotContains(r, "Username:")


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
        self.signup(home_location=" Missoula,  MT ", location_weight="low")

        # Assert
        user = get_user_model().objects.get(username="monte")
        self.assertEqual((user.home_location, user.location_weight), ("Missoula, MT", "low"))
        self.assertEqual(user.search_radius, "any")

    def test_uses_no_location_and_top_priority_when_both_are_left_out(self):
        # Act
        response = self.signup()

        # Assert
        self.assertRedirects(response, reverse("login"))
        user = get_user_model().objects.get(username="monte")
        self.assertEqual((user.home_location, user.location_weight), ("", "high"))

    def test_creates_no_account_when_weight_is_invalid(self):
        # Act
        response = self.signup(home_location="Missoula, MT", location_weight="max")

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertFalse(get_user_model().objects.filter(username="monte").exists())

    def test_shows_location_fields_when_signup_page_opens(self):
        # Act
        response = self.client.get(reverse("signup"))

        # Assert
        self.assertContains(response, "Where you want to work")
        self.assertContains(response, 'name="home_location"')
        self.assertContains(response, 'name="location_weight"')
