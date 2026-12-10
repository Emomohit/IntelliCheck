from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from . import evolution, passport, recommender
from .models import IntegrityPassport, VersionComparison


def txt(name, content):
    return SimpleUploadedFile(name, content.encode(), content_type='text/plain')


class EvolutionTests(TestCase):
    def test_diff_counts(self):
        old = "Alpha is first. Beta is second. Gamma is third."
        new = "Alpha is first. Beta was second. Gamma is third. Delta is new."
        r = evolution.compare_versions(old, new)
        self.assertEqual((r['added'], r['removed'], r['modified'], r['unchanged']), (1, 0, 1, 2))
        self.assertIn('<ins>', r['changes'][0]['new'])

    def test_identical(self):
        r = evolution.compare_versions("Same text here.", "Same text here.")
        self.assertEqual(r['total_changes'], 0)
        self.assertEqual(r['similarity'], 100.0)

    def test_html_is_escaped(self):
        r = evolution.compare_versions("Hello.", "<script>alert(1)</script> Hello.")
        self.assertNotIn('<script>', str(r['changes']))

    def test_view_saves_history(self):
        resp = self.client.post(reverse('evolution_tracker'), {
            'old_version': txt('a.txt', 'One. Two.'), 'new_version': txt('b.txt', 'One. Three.')})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(VersionComparison.objects.count(), 1)
        pk = VersionComparison.objects.first().pk
        self.assertEqual(self.client.get(reverse('evolution_detail', args=[pk])).status_code, 200)

    def test_view_requires_both(self):
        resp = self.client.post(reverse('evolution_tracker'), {'old_version': txt('a.txt', 'x y')})
        self.assertContains(resp, 'upload both')


class RecommenderTests(TestCase):
    def test_keywords(self):
        kws = recommender.extract_keywords(
            "Neural networks learn representations. Neural networks need data. Graph neural networks.")
        self.assertIn('neural networks', kws)

    def test_view_with_mocked_api(self):
        fake = [{'title': 'Paper A', 'authors': ['X'], 'year': 2020, 'venue': 'J', 'cited_by': 5,
                 'url': 'https://doi.org/x', 'abstract': '', 'citation': 'X (2020). Paper A.',
                 'source': 'OpenAlex'}]
        with mock.patch.object(recommender, '_openalex', return_value=fake):
            resp = self.client.post(reverse('source_recommendation'),
                                    {'text': 'machine learning models for image classification ' * 5})
        self.assertContains(resp, 'Paper A')

    def test_api_failure_is_graceful(self):
        with mock.patch.object(recommender, '_openalex', side_effect=Exception('down')), \
             mock.patch.object(recommender, '_crossref', side_effect=Exception('down')):
            resp = self.client.post(reverse('source_recommendation'),
                                    {'text': 'machine learning models for image classification ' * 5})
        self.assertContains(resp, 'temporarily unreachable')


class PassportTests(TestCase):
    def issue(self, content='hello world'):
        return self.client.post(reverse('passport_issue'), {'document': txt('doc.txt', content)})

    def test_issue_hash_and_qr(self):
        resp = self.issue()
        p = IntegrityPassport.objects.get()
        import hashlib
        self.assertEqual(p.sha256, hashlib.sha256(b'hello world').hexdigest())
        self.assertTrue(p.passport_id.startswith('IC-'))
        self.assertContains(resp, 'data:image/svg+xml;base64,')

    def test_same_file_reuses_passport(self):
        self.issue(); self.issue()
        self.assertEqual(IntegrityPassport.objects.count(), 1)

    def test_verify_valid_and_file_match(self):
        self.issue()
        p = IntegrityPassport.objects.get()
        url = reverse('passport_verify', args=[p.token])
        self.assertContains(self.client.get(url), 'Authentic passport')
        ok = self.client.post(url, {'document': txt('doc.txt', 'hello world')})
        self.assertContains(ok, 'File matches')
        bad = self.client.post(url, {'document': txt('doc.txt', 'hello w0rld')})
        self.assertContains(bad, 'does NOT match')

    def test_forged_token_rejected(self):
        self.issue()
        p = IntegrityPassport.objects.get()
        forged = p.token[:-3] + ('aaa' if not p.token.endswith('aaa') else 'bbb')
        self.assertContains(self.client.get(reverse('passport_verify', args=[forged])), 'Invalid passport')
        self.assertIsNone(passport.read_token('garbage'))

    def test_lookup_by_id(self):
        self.issue()
        p = IntegrityPassport.objects.get()
        resp = self.client.post(reverse('passport_verify_form'), {'passport_id': p.passport_id.lower()})
        self.assertContains(resp, 'Authentic passport')

    def test_rejects_bad_type(self):
        bad = SimpleUploadedFile('x.exe', b'MZ', content_type='application/octet-stream')
        self.assertContains(self.client.post(reverse('passport_issue'), {'document': bad}), 'Unsupported')


class PageSmokeTests(TestCase):
    def test_pages_render(self):
        for name in ('home', 'dashboard', 'evolution_tracker', 'source_recommendation',
                     'passport_issue', 'passport_verify_form', 'ai_detection',
                     'citation_verification', 'originality_improver'):
            resp = self.client.get(reverse(name))
            self.assertEqual(resp.status_code, 200, name)


class MergedFeaturesTests(TestCase):
    def test_citation_verification_apa_and_quality_checks(self):
        doc = (
            "Machine learning improves diagnostics (Smith, 2020). "
            "Deep neural networks also help (Doe, 2021). "
            "Missing ref here (Ghost, 2022).\n\n"
            "References\n"
            "Smith, A. (2020). Clinical AI Systems. Journal of AI.\n"
            "Doe, J. (2021). Deep Networks in Care. Medical Press.\n"
            "Doe, J. (2021). Deep Networks in Care. Medical Press.\n"
            "Unused, K. (2019). Extra Reference Entry. Archive.\n"
        )
        resp = self.client.post(reverse('citation_verification'), {'document': txt('paper.txt', doc)})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'APA / Author-Year')
        self.assertContains(resp, '(Ghost, 2022)')
        self.assertContains(resp, 'Unused, K.')

    def test_citation_verification_ieee_numeric(self):
        doc = (
            "Transformer architectures enable long-range attention [1] and strong retrieval [2].\n\n"
            "References\n"
            "[1] A. Vaswani, \"Attention Is All You Need,\" NeurIPS, 2017.\n"
            "[3] B. Unused, \"Extra Paper,\" Conf, 2020.\n"
        )
        resp = self.client.post(reverse('citation_verification'), {'document': txt('ieee.txt', doc)})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'IEEE / Numeric')

    def test_ai_detection_view_with_mocked_gemini(self):
        from types import SimpleNamespace
        import json
        payload = {
            "ai_likelihood_score": 65,
            "classification": "Mixed",
            "summary": "Some repetitive structure observed.",
            "indicators": ["Uniform sentence rhythm"],
            "segments": [{
                "text": "The model demonstrates remarkable efficiency across benchmarks.",
                "ai_likelihood": 72,
                "indicators": ["Formulaic phrasing"],
            }],
        }
        fake_interaction = SimpleNamespace(output_text=json.dumps(payload), steps=[])
        with mock.patch('analyzer.ai_detector._get_client', return_value=object()), \
             mock.patch('analyzer.ai_detector._create_interaction', return_value=fake_interaction):
            body = "The model demonstrates remarkable efficiency across benchmarks. " * 4
            resp = self.client.post(reverse('ai_detection'), {'document': txt('essay.txt', body)})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '65%')
        self.assertContains(resp, 'Mixed')
        self.assertContains(resp, 'Uniform sentence rhythm')

    def test_ai_detection_rejects_short_text(self):
        resp = self.client.post(reverse('ai_detection'), {'document': txt('short.txt', 'Too short.')})
        self.assertContains(resp, 'at least 150 characters')

    def test_originality_improver_view_with_mocked_gemini(self):
        from types import SimpleNamespace
        import json
        payload = {
            "alternatives": [
                {"version": "Version 1: Clear", "text": "Rewrite one.", "changes": "Improved clarity."},
                {"version": "Version 2: Concise", "text": "Rewrite two.", "changes": "Tightened phrasing."},
                {"version": "Version 3: Detailed", "text": "Rewrite three.", "changes": "Added nuance."},
            ],
            "citation_suggestion": "Cite original author details.",
            "important_note": "Verify facts and cite sources.",
        }
        fake_interaction = SimpleNamespace(output_text=json.dumps(payload), steps=[])
        with mock.patch('analyzer.gemini_service._get_client', return_value=object()), \
             mock.patch('analyzer.gemini_service._create_interaction', return_value=fake_interaction):
            resp = self.client.post(reverse('originality_improver'), {
                'passage': 'Artificial intelligence assists doctors in medical imaging diagnosis.',
                'context': 'Healthcare research',
            })
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Rewrite one.')
        self.assertContains(resp, 'Cite original author details.')

    def test_risk_highlights_and_source_dna(self):
        from . import internet_check, views
        text = "Intro paragraph.\n\nArtificial intel-\nligence transforms modern research across labs."
        matches = [{
            'document_excerpt': 'Artificial intelligence transforms modern research across labs.',
            'source_excerpt': 'Artificial intelligence transforms modern research.',
            'classification': 'exact_match',
            'classification_label': 'Exact match',
            'title': 'AI Research Paper',
            'url': 'https://example.edu/ai',
            'domain': 'example.edu',
            'confidence': 95,
            'overlap': 100,
            'words': 7,
            'explanation': 'Verbatim match.',
        }]
        highlights = internet_check.build_document_highlights(text, matches)
        self.assertTrue(any(h['classification'] == 'exact_match' for h in highlights))
        self.assertEqual(''.join(h['text'] for h in highlights), text)

        dna = views._build_source_dna([*matches, {'url': 'javascript:alert(1)'}])
        self.assertEqual(len(dna), 1)
        self.assertEqual(dna[0]['source_url'], 'https://example.edu/ai')
