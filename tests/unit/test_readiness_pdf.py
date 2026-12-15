"""Unit tests for readiness report PDF context and rendering."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from aidrin.report.pdf.pdf import (
    FootnoteRegistry,
    _cap_na_rows,
    _fair_value_rows,
    _kpi_tiles,
    _make_readiness_pdf_url_fetcher,
    _na_row,
    _prepare_fair_compliance,
    _prepare_fairness,
    _prepare_governance,
    _prepare_overview,
    build_pdf_context,
    fmt_num,
    fmt_pct,
    pdf_filename,
    readiness_pdf_logo_uri,
    render_readiness_report_pdf,
)


class TestReadinessPdfFormatters(unittest.TestCase):
    def test_fmt_pct(self):
        self.assertEqual(fmt_pct(0.912), "91.20%")
        self.assertEqual(fmt_pct(None), "N/A")

    def test_formatters_treat_non_finite_values_as_not_available(self):
        for value in (float("nan"), float("inf"), float("-inf")):
            self.assertEqual(fmt_pct(value), "N/A")
            self.assertEqual(fmt_num(value), "N/A")

    def test_kpi_tiles_survive_non_finite_values(self):
        """A NaN KPI (e.g. outlier score over an all-NaN column) must not crash.

        round(float("nan")) raises "cannot convert float NaN to integer".
        """
        tiles = _kpi_tiles(
            {
                "kpis": [
                    {"id": "outlier_cleanliness", "label": "Outliers", "value": float("nan")},
                    {"id": "completeness", "label": "Completeness", "value": float("inf")},
                    {"id": "uniqueness", "label": "Uniqueness", "value": 0.5},
                ]
            }
        )
        self.assertEqual([t["display"] for t in tiles], ["N/A", "N/A", "50.00%"])
        self.assertEqual([t["width_pct"] for t in tiles], [0, 0, 50])
        self.assertEqual([t["status"] for t in tiles], ["unknown", "unknown", "poor"])


class TestReadinessPdfContext(unittest.TestCase):
    def test_prepare_overview_enriches_profiles(self):
        overview = _prepare_overview(
            {
                "file_metadata": {"datetime_count": 1, "boolean_count": 2},
                "feature_profiles": [
                    {
                        "feature": "age",
                        "type": "numerical",
                        "dtype": "int64",
                        "status": "good",
                    }
                ],
            }
        )
        self.assertEqual(overview["other_count"], 3)
        self.assertEqual(overview["profiles"][0]["type_abbr"], "N")
        self.assertNotIn("poor_count", overview)
        self.assertNotIn("warn_count", overview)
        self.assertNotIn("status_label", overview["profiles"][0])

    def test_build_pdf_context_includes_overview(self):
        sections = {
            "dataset-overview": {
                "file_metadata": {"file_name": "data.csv", "rows": 10, "columns": 2},
                "feature_profiles": [
                    {
                        "feature": "age",
                        "type": "numerical",
                        "dtype": "int64",
                        "pct_missing": 0.0,
                        "n_unique": 10,
                        "pct_dominant": 0.1,
                        "status": "good",
                        "summary": "ok",
                    }
                ],
                "feature_profiles_meta": {"total": 1, "shown": 1, "truncated": False},
            },
            "data-quality": {
                "grade": 0.95,
                "grade_status": "good",
                "kpis": [
                    {
                        "id": "completeness",
                        "label": "Completeness",
                        "value": 0.95,
                        "status": "good",
                        "hint": "hint",
                    }
                ],
                "auto_selection": {
                    "selection_criteria": {
                        "analysis_scope": {
                            "selected": "all columns",
                            "rule": "rule",
                        }
                    }
                },
                "needs_attention": {},
            },
            "impact-on-ai": {
                "grade": 0.8,
                "grade_status": "warning",
                "kpis": [],
                "auto_selection": {"selection_criteria": {"columns_analyzed": {}}},
                "needs_attention": {},
            },
            "fairness-bias": {
                "grade": 0.8,
                "grade_status": "warning",
                "kpis": [],
                "auto_selection": {"selection_criteria": {}},
                "needs_attention": {},
            },
            "data-governance": {
                "grade": 0.8,
                "grade_status": "warning",
                "kpis": [],
                "auto_selection": {"selection_criteria": {}},
                "needs_attention": {},
            },
        }
        context = build_pdf_context(file_name="data.csv", sections=sections)
        self.assertEqual(context["file_name"], "data.csv")
        self.assertIn("overview", context)
        self.assertEqual(context["overview"]["profiles"][0]["type_abbr"], "N")
        self.assertTrue(context["glossary"])

    def test_build_pdf_context_fair_details_only_when_include_details(self):
        fair = {
            "FAIR Compliance Checks": {
                "Total Checks": "2/4",
                "Findable Checks": "1/1",
                "Accessible Checks": "1/1",
                "Interoperable Checks": "0/1",
                "Reusable Checks": "0/1",
            },
            "Findable": {"identifier": "x"},
            "Other": {"extra_field": "value"},
            "Original Metadata": {"nested": {"title": "Dataset"}},
            "Pie chart": "abc",
        }
        sections = {
            "dataset-overview": {"file_metadata": {}, "feature_profiles": []},
            "data-quality": {
                "grade": 1,
                "grade_status": "good",
                "kpis": [],
                "needs_attention": {},
            },
            "impact-on-ai": {
                "grade": 1,
                "grade_status": "good",
                "kpis": [],
                "needs_attention": {},
            },
            "fairness-bias": {
                "grade": 1,
                "grade_status": "good",
                "kpis": [],
                "needs_attention": {},
            },
            "data-governance": {
                "grade": 1,
                "grade_status": "good",
                "kpis": [],
                "needs_attention": {},
            },
        }
        scorecard = build_pdf_context(
            file_name="data.csv", sections=sections, fair_data=fair, include_details=False
        )
        full = build_pdf_context(
            file_name="data.csv", sections=sections, fair_data=fair, include_details=True
        )
        self.assertFalse(scorecard["include_details"])
        self.assertIsNotNone(scorecard["fair_compliance"])
        self.assertEqual(len(scorecard["fair_compliance"]["principles"]), 4)
        self.assertEqual(scorecard["section_details"], {})
        self.assertTrue(full["include_details"])
        fair_details = full["section_details"]["fair"]
        self.assertIsNotNone(fair_details)
        titles = [b.get("title") for b in fair_details["blocks"]]
        self.assertIn("FAIR Compliance Checks", titles)
        self.assertIn("Other", titles)
        self.assertIn("Original Metadata", titles)
        self.assertNotIn("Findable", titles)
        self.assertNotIn("Pie chart", titles)

    def test_footnote_registry_scopes_per_section(self):
        registry = FootnoteRegistry()
        dq = registry.section("data_quality")
        impact = registry.section("impact")
        self.assertIn("1", str(dq.ref("pct_missing")))
        self.assertIn("1", str(impact.ref("leakage_safety")))
        self.assertEqual(len(dq.entries()), 1)
        self.assertEqual(len(impact.entries()), 1)
        dq.ref("n_unique")
        self.assertEqual(len(dq.entries()), 2)
        self.assertEqual(dq.entries()[1]["term"], "# unique")

    def test_cap_na_rows_limits_tall_blocks(self):
        rows = [
            _na_row("a", secondary="detail"),
            _na_row("b", secondary="detail"),
            _na_row("c", secondary="detail"),
            _na_row("d", secondary="detail"),
            _na_row("e", secondary="detail"),
            _na_row("f", secondary="detail"),
        ]
        kept, more = _cap_na_rows(rows, line_budget=8.0, max_rows=6, min_rows=2)
        self.assertLessEqual(len(kept), 4)
        self.assertGreater(more, 0)

    def test_cap_na_rows_keeps_simple_rows_up_to_max(self):
        rows = [_na_row(f"feature-{i}", value="1.00%") for i in range(6)]
        kept, more = _cap_na_rows(rows, line_budget=10.0, max_rows=6, min_rows=2)
        self.assertEqual(len(kept), 6)
        self.assertEqual(more, 0)

    def test_governance_high_linkage_risk_single_block(self):
        gov = {
            "kpis": [],
            "auto_selection": {"selection_criteria": {}},
            "needs_attention": {
                "high_linkage_risk": [
                    {"metric": "MM Prosecutor", "feature": "zip", "mean_risk": 0.42},
                    {"metric": "MM Marketer", "feature": "dob", "mean_risk": 0.31},
                ]
            },
        }
        prepared = _prepare_governance(gov)
        linkage_blocks = [
            b for b in prepared["needs_attention"] if b.get("glossary_key") == "high_linkage_risk"
        ]
        self.assertEqual(len(linkage_blocks), 1)
        self.assertEqual(len(linkage_blocks[0]["rows"]), 2)
        self.assertIn("(2)", linkage_blocks[0]["title"])

    def test_fair_value_rows_marks_failed_checks(self):
        rows = _fair_value_rows(
            {
                "identifier": "doi:10.1234/example",
                "title": "CHECK FAILED ❌",
            }
        )
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[0]["found"])
        self.assertFalse(rows[1]["found"])
        self.assertEqual(rows[1]["status_label"], "Missing")

    def test_prepare_fair_compliance_includes_principle_rows(self):
        fair = {
            "FAIR Compliance Checks": {
                "Total Checks": "2/4",
                "Findable Checks": "1/2",
                "Accessible Checks": "1/2",
                "Interoperable Checks": "0/0",
                "Reusable Checks": "0/0",
            },
            "Findable": {"identifier": "x", "title": "CHECK FAILED ❌"},
        }
        prepared = _prepare_fair_compliance(fair)
        self.assertIsNotNone(prepared)
        findable = prepared["principles"][0]
        self.assertEqual(findable["name"], "Findable")
        self.assertEqual(len(findable["rows"]), 2)

    def test_pdf_filename_sanitizes_name(self):
        name = pdf_filename("my data (1).csv")
        self.assertTrue(name.startswith("readiness-report-my_data__1_"))
        self.assertTrue(name.endswith(".pdf"))
        full_name = pdf_filename("my data (1).csv", full=True)
        self.assertTrue(full_name.startswith("readiness-report-full-my_data__1_"))


class TestReadinessPdfLogo(unittest.TestCase):
    def test_readiness_pdf_logo_uri_resolves_aidrin_image(self):
        uri = readiness_pdf_logo_uri()
        self.assertTrue(uri.startswith("file:"))
        self.assertTrue(uri.endswith("logoNoBackground.png"))


class TestReadinessPdfRender(unittest.TestCase):
    # Pin to the legacy (pre-70) url_fetcher shape so this test's assertions
    # are deterministic regardless of which WeasyPrint major is actually
    # installed in the environment running the suite; the modern shape is
    # covered separately in TestReadinessPdfUrlFetcherModernApi.
    @patch("aidrin.report.pdf.pdf._weasyprint_url_fetcher_base", return_value=None)
    @patch("aidrin.report.pdf.pdf._weasyprint")
    @patch("aidrin.report.pdf.pdf.render_template", return_value="<html></html>")
    @patch("aidrin.report.pdf.pdf.readiness_pdf_logo_uri", return_value="file:///tmp/logo.png")
    def test_render_readiness_report_pdf(
        self, _mock_logo, _mock_template, mock_weasyprint, _mock_url_fetcher_base
    ):
        mock_instance = MagicMock()
        mock_instance.write_pdf.return_value = b"%PDF-1.4"
        mock_html = MagicMock(return_value=mock_instance)
        mock_weasyprint.return_value = (mock_html, MagicMock())
        result = render_readiness_report_pdf({"file_name": "data.csv"})
        self.assertEqual(result, b"%PDF-1.4")
        mock_instance.write_pdf.assert_called_once()
        _mock_template.assert_called_once()
        self.assertEqual(_mock_template.call_args.kwargs["logo_url"], "file:///tmp/logo.png")
        # HTML() must receive a restricted url_fetcher (not WeasyPrint's default).
        self.assertIn("url_fetcher", mock_html.call_args.kwargs)
        self.assertTrue(callable(mock_html.call_args.kwargs["url_fetcher"]))


class TestReadinessPdfEscaping(unittest.TestCase):
    def test_fairness_pair_hint_escapes_markup(self):
        payload = '<img src="http://attacker.example/x.png">male'
        prepared = _prepare_fairness(
            {
                "auto_selection": {"selection_criteria": {}},
                "needs_attention": {
                    "representation_imbalance": [
                        {
                            "column": "gender",
                            "max_ratio": 2.0,
                            "flagged_pairs": [{"pair": payload, "ratio": 2.0}],
                        }
                    ]
                },
            }
        )
        secondary = str(prepared["needs_attention"][0]["rows"][0]["secondary"])
        self.assertNotIn("<img", secondary)
        self.assertIn("&lt;img", secondary)

    def test_governance_detail_fields_escape_markup(self):
        payload = '<img src="http://attacker.example/x.png">male'
        prepared = _prepare_governance(
            {
                "auto_selection": {"selection_criteria": {}},
                "needs_attention": {
                    "low_anonymity": [
                        {
                            "metric": "k-anonymity",
                            "value": 1,
                            "detail": payload,
                            "quasi_identifiers": ["age"],
                        }
                    ],
                    "hipaa_phi": [
                        {
                            "column": "notes",
                            "types": [payload],
                            "total_flags": 1,
                        }
                    ],
                    "high_linkage_risk": [
                        {
                            "metric": "MM",
                            "feature": "zip",
                            "detail": payload,
                            "mean_risk": 0.9,
                        }
                    ],
                    "attribute_disclosure": [
                        {
                            "metric": "t-closeness",
                            "value": 0.4,
                            "detail": payload,
                            "sensitive_attribute": "diagnosis",
                        }
                    ],
                },
            }
        )
        for block in prepared["needs_attention"]:
            for row in block["rows"]:
                secondary = row.get("secondary")
                if secondary is None:
                    continue
                text = str(secondary)
                self.assertNotIn("<img", text, msg=block["title"])
                self.assertIn("&lt;img", text, msg=block["title"])


class TestReadinessPdfUrlFetcherLegacyApi(unittest.TestCase):
    """WeasyPrint <70: url_fetcher is a plain callable delegating to
    weasyprint.default_url_fetcher.

    Each test pins the detection hook to force this branch, so the outcome
    does not depend on which WeasyPrint major happens to be installed in the
    environment running the suite (see TestReadinessPdfUrlFetcherModernApi
    for the WeasyPrint 70+ branch).
    """

    def test_blocks_remote_http_urls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "static").mkdir()
            with patch("aidrin.report.pdf.pdf._weasyprint_url_fetcher_base", return_value=None):
                fetcher = _make_readiness_pdf_url_fetcher([root / "static"])
            self.assertTrue(callable(fetcher))
            with self.assertRaises(ValueError):
                fetcher("http://attacker.example/x.png")

    def test_blocks_file_urls_outside_allowed_roots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            allowed = root / "static"
            allowed.mkdir()
            outside = root / "secret.txt"
            outside.write_text("nope", encoding="utf-8")
            with patch("aidrin.report.pdf.pdf._weasyprint_url_fetcher_base", return_value=None):
                fetcher = _make_readiness_pdf_url_fetcher([allowed])
            with self.assertRaises(ValueError) as ctx:
                fetcher(outside.as_uri())
            self.assertIn("Blocked file URL outside allowed roots", str(ctx.exception))

    def test_allows_file_under_allowed_root(self):
        import sys

        fake_weasy = MagicMock()
        fake_weasy.default_url_fetcher.return_value = {
            "string": b"png",
            "mime_type": "image/png",
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            allowed = root / "static"
            allowed.mkdir()
            asset = allowed / "logo.png"
            asset.write_bytes(b"png")
            with (
                patch("aidrin.report.pdf.pdf._weasyprint_url_fetcher_base", return_value=None),
                patch.dict(sys.modules, {"weasyprint": fake_weasy}),
            ):
                fetcher = _make_readiness_pdf_url_fetcher([allowed])
                result = fetcher(asset.as_uri())
            self.assertEqual(result["mime_type"], "image/png")
            fake_weasy.default_url_fetcher.assert_called_once()


class TestReadinessPdfUrlFetcherModernApi(unittest.TestCase):
    """WeasyPrint 70+: url_fetcher must be a weasyprint.urls.URLFetcher
    instance whose fetch() method WeasyPrint calls directly.

    A minimal stand-in base class plays the role of weasyprint.urls.URLFetcher
    so these tests don't require WeasyPrint 70 (or its native libraries) to be
    installed; the detection hook is monkeypatched to force this branch.
    """

    class _FakeURLFetcherBase:
        def __init__(self, *args, **kwargs):
            self.init_args = args
            self.init_kwargs = kwargs

        def fetch(self, url):
            return {"delegated": url}

    def _make_fetcher(self, allowed_roots):
        with patch(
            "aidrin.report.pdf.pdf._weasyprint_url_fetcher_base",
            return_value=self._FakeURLFetcherBase,
        ):
            return _make_readiness_pdf_url_fetcher(allowed_roots)

    def test_returns_url_fetcher_subclass_instance_with_fetch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "static").mkdir()
            fetcher = self._make_fetcher([root / "static"])
        self.assertIsInstance(fetcher, self._FakeURLFetcherBase)
        self.assertTrue(hasattr(fetcher, "fetch"))

    def test_blocks_remote_http_urls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "static").mkdir()
            fetcher = self._make_fetcher([root / "static"])
            with self.assertRaises(ValueError):
                fetcher.fetch("http://attacker.example/x.png")

    def test_blocks_file_urls_outside_allowed_roots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            allowed = root / "static"
            allowed.mkdir()
            outside = root / "secret.txt"
            outside.write_text("nope", encoding="utf-8")
            fetcher = self._make_fetcher([allowed])
            with self.assertRaises(ValueError) as ctx:
                fetcher.fetch(outside.as_uri())
            self.assertIn("Blocked file URL outside allowed roots", str(ctx.exception))

    def test_blocks_non_local_file_netloc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            allowed = root / "static"
            allowed.mkdir()
            fetcher = self._make_fetcher([allowed])
            with self.assertRaises(ValueError) as ctx:
                fetcher.fetch("file://attacker-host/static/x.png")
            self.assertIn("Blocked non-local file URL", str(ctx.exception))

    def test_allows_file_under_allowed_root_and_delegates_to_super_fetch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            allowed = root / "static"
            allowed.mkdir()
            asset = allowed / "logo.png"
            asset.write_bytes(b"png")
            fetcher = self._make_fetcher([allowed])
            result = fetcher.fetch(asset.as_uri())
        # The fake base's fetch() ran, proving the subclass delegated via
        # super().fetch() after the policy check passed.
        self.assertEqual(result, {"delegated": asset.as_uri()})


if __name__ == "__main__":
    unittest.main()
