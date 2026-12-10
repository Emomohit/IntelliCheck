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
                     'passport_issue', 'passport_verify_form'):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
