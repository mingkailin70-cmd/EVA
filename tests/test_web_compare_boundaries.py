from unittest import TestCase
from unittest.mock import patch

from ports.web import data_compare, unknown_native as native


class FinalLeaseTests(TestCase):
    def setUp(self):
        self.now = 0
        self.clock = self.enterContext(patch.object(native, "time"))
        self.clock.monotonic.side_effect = lambda: self.now
        self.route = self.enterContext(patch.object(native.web, "network", return_value="same"))
        self.picker = native.NativeUnknownPicker()
        self.key = self.picker.request("owner", {"action": "offer"})["id"]
        self.job = self.picker.jobs[self.key]

    def slow_route(self):
        self.now = self.job["lease"]
        return "same"

    def test_status_cannot_renew_expired_observation(self):
        self.job.update(state="observed", result={"passages": ["old"]})
        self.route.side_effect = self.slow_route
        with self.assertRaises(PermissionError):
            self.picker.request("owner", dict(action="status", id=self.key))
        self.assertNotIn(self.key, self.picker.jobs)

    def test_final_compare_route_crosses_expiry(self):
        data = dict(data_observation="json_scalar_fields")
        self.job.update(state="observed", first_result=data, result=data)

        def compare(*args):
            self.route.side_effect = self.slow_route
            return {"comparison": "literal_equal"}

        with patch.object(data_compare, "enabled", return_value=True), patch.object(data_compare, "compare", compare):
            with self.assertRaises(PermissionError):
                self.picker.request("owner", dict(action="compare_data", id=self.key, selection=[], conditions={}))
        self.assertNotIn(self.key, self.picker.jobs)

    def test_final_read_route_crosses_expiry(self):
        proposal = self.picker.choose_local(self.key, "https://www.example.org/a", "co2")

        def read(*args):
            self.route.side_effect = self.slow_route
            return {"passages": ["old"]}

        with patch.object(self.job["reader"], "confirm", read):
            with self.assertRaises(PermissionError):
                self.picker.confirm_local(self.key, proposal)
        self.assertNotIn(self.key, self.picker.jobs)


class DeclaredPeriodTests(TestCase):
    def test_split_year_month_and_different_precision(self):
        fields = dict(quantity="CO2", unit="ppm", year="2024", month="05")
        row = {"context": [dict(kind=k, value=v) for k, v in fields.items()]}
        for period, expected, differences in [
            ("2024-05", "metadata_labels_agree", []),
            ("2024-06", "explicit_metadata_difference", ["month"]),
            ("2025-06", "explicit_metadata_difference", ["year", "month"]),
            ("2024-05-01", "metadata_pending", []),
            ("May 2024", "metadata_pending", []),
        ]:
            with self.subTest(period=period):
                conditions = dict(quantity="CO2", unit="ppm", period=period)
                self.assertEqual(data_compare.context_state(row, row, conditions), (expected, differences, False))
