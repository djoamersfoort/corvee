from datetime import datetime, timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from corvee.src.corvee import Corvee
from corvee.src.models import Persoon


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

        with patch(
            "corvee.src.corvee.timezone.localtime", return_value=friday_midday
        ):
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
            patch(
                "corvee.src.corvee.timezone.localtime", return_value=friday_midday
            ),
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