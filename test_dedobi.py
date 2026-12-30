"""Offline checks with synthetic Android accessibility responses."""
import csv
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

with patch.dict(sys.modules, {"uiautomator2": Mock()}), patch("logging.basicConfig"):
    import DeDobi as scraper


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
        config = patch.multiple(scraper, CSV_FILENAME=str(self.csv), time=self.clock, tqdm=Mock())
        config.start()
        self.addCleanup(config.stop)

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
