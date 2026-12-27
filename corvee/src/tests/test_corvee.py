from datetime import date, datetime, timedelta
from unittest.mock import MagicMock, patch

from django.test import TestCase
from django.utils import timezone

from corvee.src.corvee import Corvee
from corvee.src.models import LastSync, Persoon


class RenewListTests(TestCase):
    def create_person(self, first_name, days_ago, **kwargs):
        return Persoon.objects.create(
            first_name=first_name,
            last_name="Member",
            latest=timezone.now() - timedelta(days=days_ago),
            **kwargs,
        )

    def test_renew_list_selects_three_oldest_eligible_people(self):
        eligible = [
            self.create_person(f"Member {days_ago}", days_ago)
            for days_ago in (90, 80, 70, 60)
        ]
        absent = self.create_person("Absent", 100, absent=True, selected=True)
        recently_served = self.create_person("Recent", 1, selected=True)
        friday_midday = timezone.make_aware(datetime(2026, 12, 25, 12))

        with patch("corvee.src.corvee.timezone.localtime", return_value=friday_midday):
            Corvee.renew_list(requery_present_members=False)

        selected_ids = set(
            Persoon.objects.filter(selected=True).values_list("pk", flat=True)
        )
        self.assertEqual(selected_ids, {person.pk for person in eligible[:3]})
        absent.refresh_from_db()
        recently_served.refresh_from_db()
        self.assertFalse(absent.selected)
        self.assertTrue(absent.absent)
        self.assertFalse(recently_served.selected)

    def test_renew_list_refreshes_presence_before_selecting(self):
        present = self.create_person("Present", 90, idp_user_id="present-id")
        absent = self.create_person("Absent", 100, idp_user_id="absent-id")
        friday_midday = timezone.make_aware(datetime(2026, 12, 25, 12))

        with (
            patch("corvee.src.corvee.timezone.localtime", return_value=friday_midday),
            patch("corvee.src.corvee.PresenceApiClient") as presence_client,
        ):
            presence_client.return_value.are_present.return_value = ["present-id"]
            Corvee.renew_list()

        presence_client.return_value.are_present.assert_called_once_with("fri", "m")
        present.refresh_from_db()
        absent.refresh_from_db()
        self.assertTrue(present.selected)
        self.assertFalse(present.absent)
        self.assertFalse(absent.selected)
        self.assertTrue(absent.absent)

    def test_renew_list_uses_saturday_afternoon_presence_window(self):
        self.create_person("Present", 90, idp_user_id="present-id")
        saturday_afternoon = timezone.make_aware(datetime(2026, 12, 26, 14))

        with (
            patch(
                "corvee.src.corvee.timezone.localtime",
                return_value=saturday_afternoon,
            ),
            patch("corvee.src.corvee.PresenceApiClient") as presence_client,
        ):
            presence_client.return_value.are_present.return_value = ["present-id"]
            Corvee.renew_list()

        presence_client.return_value.are_present.assert_called_once_with("sat", "a")

    def test_renew_list_does_nothing_outside_friday_and_saturday(self):
        selected = self.create_person("Selected", 90, selected=True)
        wednesday = timezone.make_aware(datetime(2026, 12, 23, 12))

        with (
            patch("corvee.src.corvee.timezone.localtime", return_value=wednesday),
            patch("corvee.src.corvee.PresenceApiClient") as presence_client,
        ):
            Corvee.renew_list()

        presence_client.assert_not_called()
        selected.refresh_from_db()
        self.assertTrue(selected.selected)


class UpdateMembersTests(TestCase):
    def create_person(self, **kwargs):
        defaults = {
            "first_name": "Existing",
            "last_name": "Member",
            "idp_user_id": "existing-user",
        }
        defaults.update(kwargs)
        return Persoon.objects.create(**defaults)

    def test_failed_response_does_not_change_members_or_sync_date(self):
        yesterday = date.today() - timedelta(days=1)
        person = self.create_person()
        last_sync = LastSync.objects.create(last_sync_date=yesterday)
        response = MagicMock(ok=False, status_code=500, content=b"error")
        response.json.return_value = []

        with patch("corvee.src.corvee.requests.get", return_value=response):
            Corvee.update_members("access-token")

        response.json.assert_not_called()
        person.refresh_from_db()
        last_sync.refresh_from_db()
        self.assertEqual(person.first_name, "Existing")
        self.assertFalse(person.marked_for_deletion)
        self.assertEqual(last_sync.last_sync_date, yesterday)

    def test_empty_response_does_not_delete_members_or_advance_sync_date(self):
        yesterday = date.today() - timedelta(days=1)
        person = self.create_person()
        last_sync = LastSync.objects.create(last_sync_date=yesterday)
        response = MagicMock(ok=True)
        response.json.return_value = []

        with patch("corvee.src.corvee.requests.get", return_value=response):
            Corvee.update_members("access-token")

        person.refresh_from_db()
        last_sync.refresh_from_db()
        self.assertEqual(Persoon.objects.count(), 1)
        self.assertFalse(person.marked_for_deletion)
        self.assertEqual(last_sync.last_sync_date, yesterday)

    def test_successful_sync_updates_members_and_sync_date(self):
        yesterday = date.today() - timedelta(days=1)
        person = self.create_person()
        last_sync = LastSync.objects.create(last_sync_date=yesterday)
        response = MagicMock(ok=True)
        response.json.return_value = [
            {
                "id": person.pk,
                "user_id": "updated-user",
                "first_name": "Updated",
                "last_name": "Member",
                "photo": "photo",
                "types": "member",
            }
        ]

        with patch("corvee.src.corvee.requests.get", return_value=response):
            Corvee.update_members("access-token")

        person.refresh_from_db()
        last_sync.refresh_from_db()
        self.assertEqual(person.first_name, "Updated")
        self.assertEqual(person.idp_user_id, "updated-user")
        self.assertEqual(last_sync.last_sync_date, date.today())

    def test_malformed_response_rolls_back_partial_member_updates(self):
        yesterday = date.today() - timedelta(days=1)
        person = self.create_person()
        last_sync = LastSync.objects.create(last_sync_date=yesterday)
        response = MagicMock(ok=True)
        response.json.return_value = [
            {
                "id": 2,
                "user_id": "new-user",
                "first_name": "New",
                "last_name": "Member",
                "photo": "photo",
                "types": "member",
            },
            {"id": 3, "types": "member"},
        ]

        with patch("corvee.src.corvee.requests.get", return_value=response):
            with self.assertRaises(KeyError):
                Corvee.update_members("access-token")

        person.refresh_from_db()
        last_sync.refresh_from_db()
        self.assertEqual(Persoon.objects.count(), 1)
        self.assertEqual(person.first_name, "Existing")
        self.assertFalse(person.marked_for_deletion)
        self.assertEqual(last_sync.last_sync_date, yesterday)
