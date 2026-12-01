from io import BytesIO
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pymupdf
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from docx import Document

from analyzer import gemini_service, internet_check, web_sources
from analyzer.models import ComparisonHistory, InternetCheckHistory
from analyzer.utils import extract_text, sanitize_filename, validate_upload


SAMPLE_PARAGRAPH_1 = (
    "Artificial intelligence has transformed modern education by enabling automated assessment "
    "systems, adaptive tutoring platforms, and personalized feedback loops across universities."
)
SAMPLE_PARAGRAPH_2 = (
    "Climate scientists observe that global ocean temperatures have risen steadily over recent "
    "decades, driving measurable shifts in marine ecosystems and coastal weather patterns."
)
SAMPLE_PARAGRAPH_3 = (
    "Software engineering teams rely on automated regression tests, continuous integration pipelines, "
    "and peer code reviews to keep production deployments reliable and maintainable."
)
SAMPLE_TEXT = "\n\n".join([SAMPLE_PARAGRAPH_1, SAMPLE_PARAGRAPH_2, SAMPLE_PARAGRAPH_3])


def make_pdf_bytes(text):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(50, 50, 540, 780), text, fontsize=11)
    data = doc.tobytes()
    doc.close()
    return data


def make_docx_bytes(text):
    doc = Document()
    for para in text.split("\n\n"):
        doc.add_paragraph(para)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def make_uploaded(name, content, content_type):
    return SimpleUploadedFile(name, content, content_type=content_type)


class UploadValidationAndExtractionTests(TestCase):
    def test_sanitize_filename_strips_paths_and_unsafe_chars(self):
        self.assertEqual(sanitize_filename(r"C:\secret\..\..\my<file>?.pdf"), "my_file__.pdf")
        self.assertEqual(sanitize_filename("   "), "document")

    def test_valid_txt_pdf_docx_extract_text(self):
        txt = make_uploaded("sample.txt", SAMPLE_TEXT.encode("utf-8"), "text/plain")
        validate_upload(txt)
        self.assertIn("Artificial intelligence", extract_text(txt))

        utf16 = make_uploaded("sample16.txt", SAMPLE_TEXT.encode("utf-16"), "text/plain")
        validate_upload(utf16)
        self.assertIn("Climate scientists", extract_text(utf16))

        pdf = make_uploaded("sample.pdf", make_pdf_bytes(SAMPLE_TEXT), "application/pdf")
        validate_upload(pdf)
        self.assertIn("Software engineering", extract_text(pdf))

        docx = make_uploaded(
            "sample.docx",
            make_docx_bytes(SAMPLE_TEXT),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        validate_upload(docx)
        self.assertIn("Artificial intelligence", extract_text(docx))

    def test_rejects_bad_extensions_signatures_and_sizes(self):
        with self.assertRaises(ValueError):
            validate_upload(make_uploaded("bad.exe", b"MZ1234", "application/octet-stream"))

        with self.assertRaises(ValueError):
            validate_upload(make_uploaded("fake.pdf", b"not a pdf", "application/pdf"))

        with self.assertRaises(ValueError):
            validate_upload(make_uploaded("fake.docx", b"PK\x03\x04notdocx", "application/zip"))

        with self.assertRaises(ValueError):
            validate_upload(make_uploaded("empty.txt", b"", "text/plain"))

        with override_settings(MAX_UPLOAD_SIZE_MB=0):
            with self.assertRaises(ValueError):
                validate_upload(make_uploaded("big.txt", b"hello world", "text/plain"))


class ExistingFeaturesTests(TestCase):
    def test_pages_render_and_navbar_links_present(self):
        for route in ("home", "plagiarism_check", "comparison_history", "internet_plagiarism_check", "internet_check_history"):
            resp = self.client.get(reverse(route))
            self.assertEqual(resp.status_code, 200)

        home_html = self.client.get(reverse("home")).content.decode("utf-8")
        self.assertIn("Document Check", home_html)
        self.assertIn("Internet Plagiarism Check", home_html)
        self.assertIn("History", home_html)

    @patch("analyzer.views.requests.post")
    def test_local_similarity_check_and_pdf_report(self, mock_post):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "similarity_percentage": 64.5,
            "sentence_matches": [
                {
                    "document1_sentence": "Text with <tag> & symbols.",
                    "document2_sentence": "Text with <tag> & symbols.",
                    "similarity_percentage": 100.0,
                }
            ],
        }
        mock_resp.raise_for_status.return_value = None
        mock_post.return_value = mock_resp

        f1 = make_uploaded("doc1.txt", SAMPLE_TEXT.encode("utf-8"), "text/plain")
        f2 = make_uploaded("doc2.txt", SAMPLE_TEXT.encode("utf-8"), "text/plain")
        resp = self.client.post(reverse("plagiarism_check"), {"document1": f1, "document2": f2})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "64.5%")
        self.assertEqual(ComparisonHistory.objects.count(), 1)

        hist = self.client.get(reverse("comparison_history"))
        self.assertContains(hist, "doc1.txt")

        pdf_resp = self.client.post(
            reverse("download_report"),
            {
                "similarity_percentage": "64.5",
                "total_matches": "1",
                "matches": ["Document 1: Text with <tag> & symbols. | Similarity: 100%"],
            },
        )
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertEqual(pdf_resp["Content-Type"], "application/pdf")
        self.assertTrue(pdf_resp.content.startswith(b"%PDF-"))

    @patch.dict("os.environ", {"VERCEL": "1"})
    @override_settings(FASTAPI_URL="")
    def test_vercel_inprocess_fastapi_fallback(self):
        f1 = make_uploaded("doc1.txt", SAMPLE_TEXT.encode("utf-8"), "text/plain")
        f2 = make_uploaded("doc2.txt", SAMPLE_TEXT.encode("utf-8"), "text/plain")
        resp = self.client.post(reverse("plagiarism_check"), {"document1": f1, "document2": f2})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "100.0%")


class WebSourcesSafetyTests(TestCase):
    def test_blocks_local_and_excluded_hosts(self):
        for bad in (
            "http://127.0.0.1:8000/secret",
            "http://localhost/admin",
            "https://192.168.1.10/data",
            "ftp://example.com/file",
        ):
            with self.assertRaises(web_sources.SkipSource):
                web_sources.check_public_url(bad)

        self.assertTrue(web_sources.is_excluded_host("localhost"))
        self.assertTrue(web_sources.is_excluded_host("www.youtube.com"))
        self.assertFalse(web_sources.is_excluded_host("en.wikipedia.org"))

    def test_url_normalization_deduplicates_tracking_params(self):
        u1 = web_sources.normalize_url("https://www.Example.com/article/?utm_source=google&id=5")
        u2 = web_sources.normalize_url("https://example.com/article?id=5")
        self.assertEqual(u1, u2)

    @patch("analyzer.web_sources.check_public_url")
    def test_robots_and_login_page_are_respected(self, _mock_public):
        session = MagicMock()
        robots_resp = MagicMock(status_code=200, text="User-agent: *\nDisallow: /private/\n")
        session.get.return_value = robots_resp

        cache = web_sources.RobotsCache(session, timeout=5)
        self.assertFalse(cache.allowed("https://example.org/private/page"))
        self.assertTrue(cache.allowed("https://example.org/public/page"))

        with self.assertRaises(web_sources.SkipSource):
            web_sources._html_to_text(b"<html><body><form><input type='password'></form></body></html>", "utf-8")


class GeminiAndInternetCheckTests(TestCase):
    @override_settings(GEMINI_API_KEY="")
    def test_missing_api_key_shows_helpful_error(self):
        f = make_uploaded("essay.txt", SAMPLE_TEXT.encode("utf-8"), "text/plain")
        resp = self.client.post(reverse("internet_plagiarism_check"), {"document": f})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "GEMINI_API_KEY is missing")
        self.assertEqual(InternetCheckHistory.objects.count(), 0)

    def test_error_translation_does_not_leak_secrets(self):
        secret = "SECRET_TEST_GEMINI_KEY_XYZ"
        for status, msg, expected_kind in [
            (400, f"API key not valid: {secret}", "invalid_key"),
            (429, "RESOURCE_EXHAUSTED quota exceeded", "quota"),
            (404, "model not found", "model_not_found"),
            (403, "Grounding with google_search not available on free tier", "grounding_unavailable"),
        ]:
            err = gemini_service._translate_error(type("FakeErr", (Exception,), {"status_code": status})(msg))
            self.assertEqual(err.kind, expected_kind)
            self.assertNotIn(secret, err.user_message)

    @override_settings(GEMINI_API_KEY="SECRET_TEST_GEMINI_KEY_XYZ", GEMINI_MODEL="gemini-4-hydrogen")
    def test_search_only_uses_url_citation_annotations_and_supports_cse_fallback(self):
        fake_interaction = SimpleNamespace(
            steps=[
                SimpleNamespace(
                    type="google_search_call",
                    arguments=SimpleNamespace(queries=['"Artificial intelligence has transformed"']),
                ),
                SimpleNamespace(
                    type="model_output",
                    content=[
                        SimpleNamespace(
                            type="text",
                            text="See https://invented-not-cited.example/fake",
                            annotations=[
                                SimpleNamespace(
                                    type="url_citation",
                                    url="https://en.wikipedia.org/wiki/AI_in_education",
                                    title="AI in education",
                                )
                            ],
                        )
                    ],
                ),
            ]
        )
        fake_client = MagicMock()
        fake_client.interactions.create.return_value = fake_interaction

        found = gemini_service.search_sources_for_excerpt("Artificial intelligence", client=fake_client)
        self.assertEqual(
            found["urls"],
            [{"url": "https://en.wikipedia.org/wiki/AI_in_education", "title": "AI in education"}],
        )
        self.assertEqual(found["queries"], ['"Artificial intelligence has transformed"'])

    @override_settings(
        GEMINI_API_KEY="SECRET_TEST_GEMINI_KEY_XYZ",
        GOOGLE_SEARCH_API_KEY="CSE_SECRET_KEY",
        GOOGLE_SEARCH_CX="CSE_CX_123",
    )
    @patch("analyzer.gemini_service.requests.get")
    def test_cse_fallback_when_grounding_unavailable(self, mock_get):
        fake_client = MagicMock()
        fake_client.interactions.create.side_effect = type("BadReq", (Exception,), {"status_code": 400})(
            "Grounding with google_search is not available on free tier"
        )
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: {"items": [{"link": "https://example.edu/paper", "title": "Paper"}]},
        )
        found = gemini_service.search_sources_for_excerpt("Artificial intelligence in schools", client=fake_client)
        self.assertEqual(found["urls"], [{"url": "https://example.edu/paper", "title": "Paper"}])

    @override_settings(
        GEMINI_API_KEY="SECRET_TEST_GEMINI_KEY_XYZ",
        GOOGLE_SEARCH_API_KEY="",
        GOOGLE_SEARCH_CX="",
    )
    @patch("analyzer.gemini_service.requests.get")
    def test_public_api_fallback_on_free_tier_grounding_429(self, mock_get):
        fake_client = MagicMock()
        # First call (with google_search) hits 429; second ungrounded ping succeeds.
        fake_client.interactions.create.side_effect = [
            type("RateErr", (Exception,), {"status_code": 429})("You exceeded your current quota"),
            SimpleNamespace(output_text="OK"),
        ]
        mock_get.side_effect = [
            MagicMock(
                status_code=200,
                json=lambda: {
                    "query": {
                        "pages": {
                            "1": {"index": 1, "title": "Artificial intelligence", "fullurl": "https://en.wikipedia.org/wiki/Artificial_intelligence"}
                        }
                    }
                },
            ),
            MagicMock(status_code=200, json=lambda: {"results": []}),
        ]
        found = gemini_service.search_sources_for_excerpt("Artificial intelligence in schools", client=fake_client)
        self.assertEqual(found["provider"], "public_apis")
        self.assertEqual(found["urls"][0]["url"], "https://en.wikipedia.org/wiki/Artificial_intelligence")

    @override_settings(GEMINI_API_KEY="SECRET_TEST_GEMINI_KEY_XYZ")
    @patch("analyzer.internet_check._fetch_sources")
    @patch("analyzer.internet_check._discover_sources")
    @patch("analyzer.internet_check.gemini_service.classify_matches")
    @patch("analyzer.internet_check.gemini_service._get_client")
    def test_end_to_end_matching_no_double_count_history_pdf_and_no_secret_leak(
        self, mock_client, mock_classify, mock_discover, mock_fetch
    ):
        mock_client.return_value = MagicMock()
        mock_discover.return_value = (
            [
                {"url": "https://example.edu/ai", "title": "AI Article"},
                {"url": "https://mirror.example.org/ai", "title": "AI Mirror"},
            ],
            ['"Artificial intelligence has transformed"'],
            [],
            "gemini_grounding",
        )
        # Source 1 contains paragraph 1 verbatim; Source 2 also contains paragraph 1
        # (tests no double counting!) and paragraph 3 paraphrased.
        source1_text = (
            "Unrelated intro sentence with enough words here. "
            + SAMPLE_PARAGRAPH_1
            + " Additional concluding remarks about university policies."
        )
        source2_text = (
            SAMPLE_PARAGRAPH_1
            + " Software teams depend on automated regression checks, continuous integration pipelines, "
            "and peer code reviews for reliable maintainable production releases."
        )
        mock_fetch.return_value = (
            [
                {
                    "url": "https://example.edu/ai",
                    "final_url": "https://example.edu/ai",
                    "title": "AI Article",
                    "domain": "example.edu",
                    "text": source1_text,
                },
                {
                    "url": "https://mirror.example.org/ai",
                    "final_url": "https://mirror.example.org/ai",
                    "title": "AI Mirror",
                    "domain": "mirror.example.org",
                    "text": source2_text,
                },
            ],
            [],
        )

        def fake_classify(pairs, client=None):
            out = {}
            for p in pairs:
                if "Artificial intelligence" in p["document_text"]:
                    out[p["id"]] = {
                        "classification": "exact_match",
                        "confidence": 0.98,
                        "explanation": "Matches the source sentence word for word.",
                    }
                else:
                    out[p["id"]] = {
                        "classification": "paraphrased_similarity",
                        "confidence": 0.82,
                        "explanation": "Rewords the same software engineering practices.",
                    }
            return out

        mock_classify.side_effect = fake_classify

        for filename, content, ctype in [
            ("doc.txt", SAMPLE_TEXT.encode("utf-8"), "text/plain"),
            ("doc.docx", make_docx_bytes(SAMPLE_TEXT), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
            ("doc.pdf", make_pdf_bytes(SAMPLE_TEXT), "application/pdf"),
        ]:
            with self.subTest(filename=filename):
                upload = make_uploaded(filename, content, ctype)
                resp = self.client.post(reverse("internet_plagiarism_check"), {"document": upload})
                self.assertEqual(resp.status_code, 200)
                html = resp.content.decode("utf-8")
                self.assertNotIn("SECRET_TEST_GEMINI_KEY_XYZ", html)
                self.assertIn("Estimated Result (Discovered Public Sources)", html)
                self.assertIn("https://example.edu/ai", html)
                self.assertIn("Exact match", html)

                record = InternetCheckHistory.objects.first()
                self.assertIsNotNone(record)
                self.assertEqual(record.document_name, filename)
                # Paragraph 1 has 21 words; must NOT be double counted across source1 and source2.
                self.assertLessEqual(record.matched_words, record.total_words)
                self.assertEqual(record.matched_words, len(internet_check.tokenize(SAMPLE_PARAGRAPH_1)))

                hist_resp = self.client.get(reverse("internet_check_history"))
                self.assertEqual(hist_resp.status_code, 200)
                self.assertContains(hist_resp, filename)
                self.assertNotIn("SECRET_TEST_GEMINI_KEY_XYZ", hist_resp.content.decode("utf-8"))

                pdf_resp = self.client.get(reverse("internet_report", args=[record.pk]))
                self.assertEqual(pdf_resp.status_code, 200)
                self.assertEqual(pdf_resp["Content-Type"], "application/pdf")
                self.assertTrue(pdf_resp.content.startswith(b"%PDF-"))
                self.assertNotIn(b"SECRET_TEST_GEMINI_KEY_XYZ", pdf_resp.content)

    @override_settings(GEMINI_API_KEY="SECRET_TEST_GEMINI_KEY_XYZ")
    @patch("analyzer.internet_check._fetch_sources", return_value=([], []))
    @patch("analyzer.internet_check._discover_sources", return_value=([], [], [], "gemini_grounding"))
    @patch("analyzer.internet_check.gemini_service._get_client", return_value=MagicMock())
    def test_zero_matches_shows_explicit_disclaimer_not_zero_percent_claim(self, *_mocks):
        upload = make_uploaded("original.txt", SAMPLE_TEXT.encode("utf-8"), "text/plain")
        resp = self.client.post(reverse("internet_plagiarism_check"), {"document": upload})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "No matching source found in the sources checked")
        self.assertContains(resp, "does not guarantee")
