"""Exercise manual collector control flow with fake clipboard/window/browser adapters."""
from datetime import datetime
import io
import os
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import collect_sold


class CollectionWorkflowTest(unittest.TestCase):
    def test_clipboard_wait_rejects_non_sale_text_and_keeps_valid_copy(self):
        valid = "Sold Nov 20, 2026\nIntel Core i7-8700\nPre-Owned\n$50.00\nFree delivery\n"
        clip = SimpleNamespace(text=mock.Mock(side_effect=["old text", "not a sold page", valid]))
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(collect_sold, "RAW_DIR", folder), mock.patch(
            "collect_sold.time.sleep"), mock.patch("sys.stdout", new_callable=io.StringIO):
            rows, path = collect_sold.wait_for_page(clip, "cpu", 1)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["price"], 50)
            with open(path, encoding="utf-8") as source:
                self.assertEqual(source.read(), valid)
            self.assertEqual(len(os.listdir(os.path.dirname(path))), 1)

    def test_loop_stops_at_old_median_short_page_and_max_pages(self):
        recent = {"date": datetime(2026, 11, 25), "title": "CPU", "price": 50}
        old = {**recent, "date": datetime(2026, 1, 1)}
        for rows, expected in [([old] * 40, "Reached sales older"), ([recent] * 3, "Short page"),
                               ([recent] * 40, "Stopped at --max-pages")]:
            with self.subTest(expected=expected), mock.patch("collect_sold.datetime") as clock, mock.patch(
                "collect_sold.webbrowser.open") as browser, mock.patch("collect_sold.close_ebay_tab", return_value=False), mock.patch(
                "collect_sold.wait_for_page", return_value=(rows, "synthetic.txt")), mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                clock.now.return_value = datetime(2026, 11, 27)
                clip = SimpleNamespace(clear=mock.Mock())
                collect_sold.collect_part(clip, "cpu", 30, 1, 1)
                browser.assert_called_once()
                clip.clear.assert_called_once()
                self.assertIn(expected, out.getvalue())

    def test_collection_interrupt_retains_control_without_build_or_browser_mutation(self):
        with mock.patch("collect_sold.webbrowser.open"), mock.patch("collect_sold.wait_for_page", side_effect=KeyboardInterrupt), mock.patch(
            "collect_sold.close_ebay_tab") as close, mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            collect_sold.collect_part(SimpleNamespace(clear=mock.Mock()), "cpu", 30, 1, 2)
        close.assert_not_called()
        self.assertIn("Skipped the rest", out.getvalue())

    def test_tab_close_only_targets_an_ebay_foreground_window(self):
        # All Win32 calls are fakes. Never send Ctrl+W to the user's desktop.
        for title, expected in [("Editor", False), ("CPU results | eBay", True)]:
            user32 = mock.Mock()
            user32.GetWindowTextW.side_effect = lambda handle, buffer, size: setattr(buffer, "value", title)
            with self.subTest(title=title), mock.patch.object(collect_sold.sys, "platform", "win32"), mock.patch.object(
                collect_sold.ctypes, "windll", SimpleNamespace(user32=user32), create=True), mock.patch("collect_sold.time.sleep"):
                self.assertEqual(collect_sold.close_ebay_tab(), expected)
            self.assertEqual(user32.keybd_event.call_count, 4 if expected else 0)
