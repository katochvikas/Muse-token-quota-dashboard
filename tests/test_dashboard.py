import copy
from html.parser import HTMLParser
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import muse_token_quota_dashboard as dash


def sample():
    return copy.deepcopy(dash.SAMPLE_SNAPSHOT)


class _VisibleTextParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip_depth += 1
        for name, value in attrs:
            if name in ("placeholder", "aria-label", "title") and value:
                self.parts.append(value)

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip_depth:
            self.skip_depth -= 1

    def handle_data(self, data):
        if not self.skip_depth:
            self.parts.append(data)


def visible_text(html_text):
    parser = _VisibleTextParser()
    parser.feed(html_text)
    return " ".join(parser.parts)


class ValidationTests(unittest.TestCase):
    def test_sample_validates_without_sum_warnings(self):
        warnings = dash.validate_snapshot(sample())
        self.assertFalse(any("do not sum" in warning for warning in warnings))

    def test_unknown_field_rejected(self):
        data = sample()
        data["surprise"] = "value"
        with self.assertRaises(dash.DashboardError):
            dash.validate_snapshot(data)

    def test_unknown_nested_field_rejected(self):
        data = sample()
        data["quota"]["secret_note"] = "value"
        with self.assertRaises(dash.DashboardError):
            dash.validate_snapshot(data)

    def test_missing_field_rejected(self):
        data = sample()
        del data["quota"]["reset_at"]
        with self.assertRaises(dash.DashboardError):
            dash.validate_snapshot(data)

    def test_boolean_count_rejected(self):
        data = sample()
        data["windows"]["weekly"]["total"] = True
        with self.assertRaises(dash.DashboardError):
            dash.validate_snapshot(data)

    def test_negative_count_rejected(self):
        data = sample()
        data["activity"]["browser_tasks"] = -1
        with self.assertRaises(dash.DashboardError):
            dash.validate_snapshot(data)

    def test_numeric_string_rejected(self):
        data = sample()
        data["windows"]["all"]["rows"] = "5200"
        with self.assertRaises(dash.DashboardError):
            dash.validate_snapshot(data)

    def test_percent_range_rejected(self):
        data = sample()
        data["quota"]["percent_used"] = 101
        with self.assertRaises(dash.DashboardError):
            dash.validate_snapshot(data)

    def test_hyphen_label_rejected_with_field_name(self):
        data = sample()
        data["conversations"][0]["label"] = "Main-chat"
        with self.assertRaises(dash.DashboardError) as caught:
            dash.validate_snapshot(data)
        self.assertIn("conversations[0].label", str(caught.exception))

    def test_dash_note_rejected(self):
        data = sample()
        data["method_notes"][0] = "A note — with a dash."
        with self.assertRaises(dash.DashboardError):
            dash.validate_snapshot(data)

    def test_duplicate_keys_rejected(self):
        raw = b'{"schema_version": 1, "schema_version": 1}'
        with self.assertRaises(dash.DashboardError):
            dash.load_snapshot_bytes(raw)

    def test_nan_rejected(self):
        raw = b'{"schema_version": NaN}'
        with self.assertRaises(dash.DashboardError):
            dash.load_snapshot_bytes(raw)

    def test_infinity_rejected(self):
        raw = b'{"schema_version": Infinity}'
        with self.assertRaises(dash.DashboardError):
            dash.load_snapshot_bytes(raw)

    def test_deep_nesting_rejected(self):
        value = current = {}
        for _ in range(30):
            current["next"] = {}
            current = current["next"]
        with self.assertRaises(dash.DashboardError):
            dash.load_snapshot_bytes(json.dumps(value).encode())

    def test_oversize_snapshot_rejected(self):
        with self.assertRaises(dash.DashboardError):
            dash.load_snapshot_bytes(b"x" * (dash.MAX_SNAPSHOT_BYTES + 1))

    def test_sum_mismatch_warns(self):
        data = sample()
        data["conversations"][0]["weekly"] += 1
        warnings = dash.validate_snapshot(data)
        self.assertTrue(any("do not sum" in warning for warning in warnings))

    def test_true_zero_is_not_missing(self):
        data = sample()
        data["conversations"][0]["weekly"] = 0
        dash.validate_snapshot(data)
        html_text = dash.render_dashboard(data)
        self.assertIn('"weekly":0', html_text)


class RenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = dash.render_dashboard(sample())

    def test_caveat_is_first_disclosure_bullet(self):
        marker = "<summary><span>How quota and recorded tokens differ</span>"
        after = self.html.split(marker, 1)[1]
        first_item = re.search(r"<li>(.*?)</li>", after, flags=re.S).group(1)
        self.assertEqual(
            first_item,
            "Recorded tokens show where work went. They are not quota debit.",
        )

    def test_no_read_this_first_section(self):
        self.assertNotIn("Read this first", self.html)
        self.assertNotIn("Read it first", self.html)

    def test_sample_badge_data_present(self):
        self.assertIn("Sample data", self.html)
        self.assertIn('"sample":true', self.html)

    def test_visible_text_has_no_hyphen_or_dash(self):
        text = visible_text(self.html)
        for char in dash.DASH_CHARS:
            self.assertNotIn(char, text)

    def test_install_prompt_has_no_hyphen(self):
        for char in dash.DASH_CHARS:
            self.assertNotIn(char, dash.INSTALL_PROMPT)

    def test_no_external_references(self):
        self.assertNotIn("http://", self.html)
        self.assertNotIn("https://", self.html)
        self.assertIsNone(re.search(r"<script[^>]+src=", self.html))
        self.assertIsNone(re.search(r"<link\b", self.html))
        self.assertIsNone(re.search(r"<img\b", self.html))

    def test_content_security_policy_present(self):
        self.assertIn("Content-Security-Policy", self.html)
        self.assertIn("default-src 'none'", self.html)
        self.assertIn("sha256-", self.html)

    def test_no_inner_html_or_eval(self):
        self.assertNotIn("innerHTML", self.html)
        self.assertNotIn("eval(", self.html)
        self.assertNotIn("document.write", self.html)

    def test_hostile_label_cannot_break_data_block(self):
        data = sample()
        data["conversations"][0]["label"] = "<script>alert(1)</script>"
        html_text = dash.render_dashboard(data)
        self.assertNotIn("<script>alert(1)</script>", html_text)
        self.assertIn("\\u003cscript\\u003e", html_text)

    def test_ampersand_and_quote_label_encoded(self):
        data = sample()
        data["conversations"][0]["label"] = 'A & "B" <C>'
        html_text = dash.render_dashboard(data)
        self.assertIn("\\u0026", html_text)
        self.assertNotIn('A & "B" <C>', html_text)

    def test_missing_split_is_null_not_zero(self):
        self.assertIn('"cached_input":{"status":"Not available yet","rows_checked":0,"total":null', self.html)
        self.assertIn("Not available yet", self.html)
        self.assertIn("never shown as zero usage", self.html)

    def test_window_totals_embedded(self):
        self.assertIn('"total":120000000', self.html)
        self.assertIn('"total":900000000', self.html)

    def test_search_qualifiers_present(self):
        for qualifier in ("type:chat", "type:work", "type:job", "is:weekly", "is:all", "is:missing"):
            self.assertIn(qualifier, self.html)

    def test_explore_controls_present(self):
        for marker in (
            'id="search"', 'id="sort"', 'id="per-page"', 'id="type-filter"',
            'id="avail-filter"', 'data-density="cards"', 'data-density="compact"',
            'data-density="minimal"', 'data-density="table"', 'data-group="type"',
            'data-group="availability"', 'id="fields-open"', 'id="clear-all"',
            'id="pager-top"', 'id="pager-bottom"',
        ):
            self.assertIn(marker, self.html)

    def test_dialogs_and_compare_present(self):
        for marker in (
            'id="details-dialog"', 'id="compare-dialog"', 'id="quick-dialog"',
            'id="shortcuts-dialog"', 'id="compare-tray"', "Compare now",
            "Compare holds two rows",
        ):
            self.assertIn(marker, self.html)

    def test_theme_and_shortcuts_present(self):
        for marker in (
            'data-theme-choice="system"', 'data-theme-choice="light"',
            'data-theme-choice="dark"', "Quick jump", "Ctrl K",
            "opens Quick jump", "focuses explore search",
        ):
            self.assertIn(marker, self.html)

    def test_print_rows_present(self):
        self.assertIn('id="print-rows"', self.html)
        self.assertIn("@media print", self.html)

    def test_sample_labels_are_generic(self):
        labels = [row["label"] for row in dash.SAMPLE_SNAPSHOT["conversations"]]
        self.assertEqual(
            labels,
            ["Main chat", "Side chat A", "Side chat B", "Not linked to a chat"],
        )

    def test_no_personal_path_or_email_in_render(self):
        self.assertNotIn("/home/", self.html)
        self.assertIsNone(re.search(r"[\w.]+@[\w.]+\.[a-z]{2,}", self.html))

    def test_large_row_set_renders(self):
        data = sample()
        data["conversations"] = [
            {
                "label": f"Side chat {index}",
                "group": "Side chats",
                "weekly": 10,
                "all": 20,
                "rows": 1,
                "note": "Synthetic row.",
            }
            for index in range(2000)
        ]
        html_text = dash.render_dashboard(data)
        self.assertIn("Side chat 1999", html_text)

    def test_example_file_matches_sample(self):
        example = json.loads((ROOT / "examples" / "sample-snapshot.json").read_text())
        self.assertEqual(example, dash.SAMPLE_SNAPSHOT)


class CliTests(unittest.TestCase):
    def test_cli_sample_generation(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "dashboard.html"
            code = dash.main(["--sample", "--output", str(output)])
            self.assertEqual(code, 0)
            self.assertIn("Token and Quota Usage", output.read_text())

    def test_cli_input_generation(self):
        with tempfile.TemporaryDirectory() as folder:
            snapshot = Path(folder) / "snapshot.json"
            output = Path(folder) / "dashboard.html"
            snapshot.write_text(json.dumps(sample()))
            code = dash.main(["--input", str(snapshot), "--output", str(output)])
            self.assertEqual(code, 0)
            self.assertTrue(output.exists())

    def test_cli_requires_input_or_sample(self):
        with tempfile.TemporaryDirectory() as folder:
            code = dash.main(["--output", str(Path(folder) / "x.html")])
            self.assertEqual(code, 2)

    def test_output_alias_input_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            snapshot = Path(folder) / "snapshot.json"
            snapshot.write_text(json.dumps(sample()))
            with self.assertRaises(dash.DashboardError):
                dash.build(snapshot, snapshot, sample=False)
            self.assertIn("schema_version", snapshot.read_text())

    def test_output_hard_link_alias_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            snapshot = Path(folder) / "snapshot.json"
            alias = Path(folder) / "alias.html"
            snapshot.write_text(json.dumps(sample()))
            os.link(snapshot, alias)
            with self.assertRaises(dash.DashboardError):
                dash.build(snapshot, alias, sample=False)

    def test_symlinked_output_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "target.html"
            link = Path(folder) / "link.html"
            target.write_text("keep me")
            link.symlink_to(target)
            with self.assertRaises(dash.DashboardError):
                dash.build(None, link, sample=True)
            self.assertEqual(target.read_text(), "keep me")

    def test_write_sample_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sample.json"
            self.assertEqual(dash.main(["--write-sample", str(path)]), 0)
            loaded = dash.load_snapshot_bytes(path.read_bytes())
            self.assertEqual(loaded, dash.SAMPLE_SNAPSHOT)


if __name__ == "__main__":
    unittest.main()
