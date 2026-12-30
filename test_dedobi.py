"""Offline checks with synthetic Android accessibility responses."""
import csv
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

android = sys.modules.get("uiautomator2")
sys.modules["uiautomator2"] = Mock()
try:
    import DeDobi as scraper
finally:
    if android is None:
        del sys.modules["uiautomator2"]
    else:
        sys.modules["uiautomator2"] = android


class Nodes(list):
    @property
    def exists(self):
        return bool(self)


class Device:
    def __init__(self):
        self.info = {"screenOn": True, "displayWidth": 1080}
        self.package = scraper.APP_PACKAGE
        self.app_start = Mock()
        self.press = Mock()
        self.swipe = Mock()
        self.arrow = Mock(info={"bounds": {"left": 950, "right": 1030}})
        self.machines = Nodes([Mock(info={"contentDescription": "Washer 14 Kg\nAvailable 3\nIn use 1"})])

    def app_current(self):
        return {"package": self.package}

    def __call__(self, **selector):
        if selector.get("packageName", self.package) != self.package:
            return Nodes()
        if "descriptionContains" in selector:
            return self.machines
        return Nodes([self.arrow])


class Scraper(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.csv = Path(tmp.name) / "data.csv"
        self.device = Device()
        self.clock = Mock()
        config = patch.multiple(scraper, CSV_FILENAME=str(self.csv), time=self.clock, tqdm=MagicMock())
        config.start()
        self.addCleanup(config.stop)

    def rows(self):
        with self.csv.open(encoding="utf-8", newline="") as f:
            return list(csv.reader(f))

    def run_steps(self, interval, steps, refresh_mins=10, results=None, entered=None):
        now = 0
        self.refreshes = []
        self.captures = []

        def sleep(seconds):
            nonlocal now
            now += seconds

        def refresh(device):
            self.refreshes.append(now)
            return True if entered is None else entered.pop(0)

        def capture(device):
            self.captures.append(now)
            return 1 if results is None else results.pop(0)

        self.clock.time.side_effect = self.clock.monotonic.side_effect = lambda: now
        self.clock.sleep.side_effect = sleep
        with patch.multiple(scraper, INTERVAL_SECONDS=interval, TOTAL_STEPS=steps,
                            REFRESH_INTERVAL_MINS=refresh_mins, init_device=Mock(return_value=self.device),
                            refresh_and_enter_shop=refresh, capture_data=capture, logger=Mock()), \
                patch("builtins.print"):
            return scraper.main()

    def test_completion_status_counts_missed_samples(self):
        self.assertEqual(self.run_steps(60, 2, results=[0, 0]), 1)
        self.assertEqual(self.run_steps(60, 2, results=[3, 0]), 1)
        self.assertEqual(self.run_steps(60, 2, results=[3, 2]), 0)

    def test_failed_navigation_does_not_sample_a_stale_page(self):
        self.run_steps(60, 3, entered=[False, True])
        self.assertEqual(len(self.refreshes), 2)
        self.assertEqual(len(self.captures), 2)

    def test_lost_machine_page_is_reopened_for_the_next_capture(self):
        self.run_steps(60, 3, results=[1, 0, 1])
        self.assertEqual(len(self.refreshes), 2)

    def test_refresh_uses_elapsed_intervals(self):
        for interval, steps, times in [(60, 11, [0, 584]), (400, 4, [0, 784, 1184]),
                                       (700, 3, [0, 684, 1384])]:
            with self.subTest(interval=interval):
                self.run_steps(interval, steps)
                start = self.captures[0]
                self.assertEqual([t - start for t in self.captures], [n * interval for n in range(steps)])
                self.assertEqual([t - start for t in self.refreshes], times)

    def test_wall_clock_correction_does_not_change_the_sleep(self):
        self.clock.time.return_value = 500
        self.clock.monotonic.return_value = 100
        scraper.sleep_until(120)
        self.clock.sleep.assert_called_once_with(20)

    def test_invalid_schedule_stops_before_launch(self):
        for config in [(0, 3), (-60, 3), (60, 0), (60, 3, 0)]:
            with self.subTest(config=config), self.assertRaises(ValueError):
                self.run_steps(*config)
        self.device.app_start.assert_not_called()

    def test_timestamp_follows_foreground_recovery(self):
        self.device.package = "other"
        self.device.app_start.side_effect = lambda package: setattr(self.device, "package", package)
        start = scraper.datetime(2026, 1, 1)
        ready = scraper.datetime(2026, 1, 1, 0, 0, 5)
        with patch.object(scraper, "datetime") as clock:
            clock.now.side_effect = lambda: ready if self.clock.sleep.called else start
            self.assertEqual(scraper.capture_data(self.device), 1)
        self.assertEqual(self.rows()[1][0], "2026-01-01 00:00:05")

    def test_connected_device_model_uses_device_metadata(self):
        self.device.device_info = {"model": "Test phone"}
        with patch.object(scraper.u2, "connect", return_value=self.device), patch("builtins.print") as output:
            self.assertIs(scraper.init_device(), self.device)
            self.assertIn("Test phone", str(output.call_args_list))

    def test_machine_names_cannot_start_a_spreadsheet_formula(self):
        self.device.machines = Nodes(Mock(info={"contentDescription": text + "\n2\n1"}) for text in [
            '  ="Dryer 21 Kg"', '+Washer 14 Kg', '＠Dryer 21 Kg', 'Washer, 14 Kg',
        ])
        self.assertEqual(scraper.capture_data(self.device), 1)
        self.assertEqual(self.rows()[1][1], "Washer, 14 Kg")

    def test_count_labels_and_plain_numbers(self):
        self.device.machines = Nodes(Mock(info={"contentDescription": text}) for text in [
            "Dryer 21 Kg\nIn use: 8\nAvailable: 1",
            "Washer 14 Kg\r\n0\r\n4",
            "Dryer 14 Kg\n   6 Available\n\n0 In Use",
        ])
        self.assertEqual(scraper.capture_data(self.device), 3)
        self.assertEqual([row[1:] for row in self.rows()[1:]], [
            ["Dryer 21 Kg", "1", "8"], ["Washer 14 Kg", "0", "4"], ["Dryer 14 Kg", "6", "0"]
        ])

    def test_skip_unrelated_or_ambiguous_machine_descriptions(self):
        self.device.machines = Nodes(Mock(info={"contentDescription": text}) for text in [
            "Discounts\nWasher 14 Kg\nAvailable 2\nIn use 1",
            "Washer 14 Kg\nAvailable: -2\nIn use: 4", "Washer 14 Kg\n2.5\n3",
            "Dryer 21 Kg\nAvailable: 1\nAvailable: 2", "Washer 14 Kg\n3\n1 or 2",
            None, "Dryer 21 Kg\nLoading",
        ])
        self.assertEqual(scraper.capture_data(self.device), 0)
        self.assertFalse(self.csv.exists())

    def test_append_to_empty_file_writes_one_header(self):
        self.csv.touch()
        for _ in range(2):
            self.assertEqual(scraper.capture_data(self.device), 1)
        header, first, second = self.rows()
        self.assertEqual(header, ["timestamp", "machine_type", "available", "in_use"])
        self.assertEqual(first[1:], ["Washer 14 Kg", "3", "1"])
        self.assertEqual(first[1:], second[1:])

    def test_linked_csv_leaves_the_target_untouched(self):
        target = self.csv.with_name("keep")
        target.touch()
        for link in (self.csv.symlink_to, self.csv.hardlink_to):
            with self.subTest(link=link.__name__):
                try:
                    link(target)
                except OSError as exc:
                    self.skipTest(str(exc))
                try:
                    with self.assertRaises(OSError):
                        scraper.capture_data(self.device)
                    self.assertEqual(target.read_bytes(), b"")
                finally:
                    self.csv.unlink()

    def test_interrupted_connection_does_not_report_a_saved_csv(self):
        import runpy
        import shutil
        script = shutil.copy(scraper.__file__, self.csv.parent)
        device_api = Mock()
        device_api.connect.side_effect = KeyboardInterrupt
        for encoding, errors in (("utf-8", "strict"), ("cp1252", "strict"), ("ascii", "surrogateescape")):
            with self.subTest(encoding=encoding), io.TextIOWrapper(
                    io.BytesIO(), encoding=encoding, errors=errors) as output:
                with patch.dict(sys.modules, {"uiautomator2": device_api}), patch("logging.basicConfig"), \
                        patch("sys.stdout", output), self.assertRaises(SystemExit) as exit_code:
                    runpy.run_path(script, run_name="__main__")
                self.assertEqual(exit_code.exception.code, 130)
                output.flush()
                self.assertNotIn(b"has been saved", output.buffer.getvalue())

    def test_linked_log_stops_before_connecting(self):
        import runpy
        import shutil
        folder = self.csv.parent
        script = shutil.copy(scraper.__file__, folder)
        try:
            (folder / "scraper.log").symlink_to(self.csv)
        except OSError as exc:
            self.skipTest(str(exc))
        with patch.dict(sys.modules, {"uiautomator2": Mock()}) as modules:
            with self.assertRaises(OSError):
                runpy.run_path(script, run_name="__main__")
            modules["uiautomator2"].connect.assert_not_called()
        self.assertFalse(self.csv.exists())

    def test_bad_header_or_interrupted_last_line_is_not_appended_to(self):
        for data in [b"other,columns\r\n", b"timestamp,machine_type,available,in_use\n2026-12-30,Was"]:
            with self.subTest(data=data):
                self.csv.write_bytes(data)
                with self.assertRaises(ValueError):
                    scraper.capture_data(self.device)
                self.assertEqual(self.csv.read_bytes(), data)

    def test_failed_relaunch_does_not_control_or_read_another_app(self):
        self.device.package = "other.app"
        scraper.refresh_and_enter_shop(self.device)
        self.device.press.assert_not_called()
        self.device.arrow.click.assert_not_called()
        self.assertEqual(scraper.capture_data(self.device), 0)
        self.assertFalse(self.csv.exists())

    def test_back_can_leave_the_app(self):
        self.device.press.side_effect = lambda key: setattr(self.device, "package", "launcher")
        self.assertFalse(scraper.refresh_and_enter_shop(self.device))
        self.device.arrow.click.assert_not_called()

    def test_focus_loss_after_click_skips_swipe(self):
        self.device.arrow.click.side_effect = lambda: setattr(self.device, "package", "other.app")
        self.assertFalse(scraper.refresh_and_enter_shop(self.device))
        self.device.swipe.assert_not_called()

    def test_starting_on_the_branch_list_does_not_back_out_of_the_app(self):
        self.device.machines.clear()
        self.device.press.side_effect = lambda key: setattr(self.device, "package", "launcher")
        self.assertTrue(scraper.refresh_and_enter_shop(self.device))
        self.device.press.assert_not_called()
        self.device.arrow.click.assert_called_once()

    def test_arrow_location_scales_with_the_display(self):
        for width, right, clicked in [(720, 688, True), (1600, 980, False)]:
            with self.subTest(width=width):
                device = Device()
                device.info["displayWidth"] = width
                device.arrow.info["bounds"] = {"left": right - 55, "right": right}
                self.assertEqual(scraper.refresh_and_enter_shop(device), clicked)
                self.assertEqual(device.arrow.click.called, clicked)

    def test_refresh_in_the_app(self):
        self.assertTrue(scraper.refresh_and_enter_shop(self.device))
        self.device.press.assert_called_once_with("back")
        self.device.arrow.click.assert_called_once()
        self.device.swipe.assert_called_once()


if __name__ == "__main__":
    unittest.main()
