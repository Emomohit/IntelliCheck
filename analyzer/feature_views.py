"""Views for Evolution Tracker, Source Recommendation, Integrity Passport, Dashboard."""
import logging

from django.db.models import Avg
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from . import evolution, passport, recommender
from .models import (
    ComparisonHistory, InternetCheckHistory, IntegrityPassport,
    RecommendationHistory, VersionComparison,
)
from .utils import extract_text, sanitize_filename, validate_upload

logger = logging.getLogger(__name__)


def _read(file):
    validate_upload(file)
    text = extract_text(file)
    if not text.strip():
        raise ValueError(f'"{sanitize_filename(file.name)}" contains no readable text.')
    return text


@require_http_methods(['GET', 'POST'])
def evolution_tracker(request):
    ctx = {'recent': VersionComparison.objects.all()[:5]}
    if request.method == 'POST':
        f_old, f_new = request.FILES.get('old_version'), request.FILES.get('new_version')
        try:
            if not f_old or not f_new:
                raise ValueError('Please upload both the old and the new version.')
            result = evolution.compare_versions(_read(f_old), _read(f_new))
            obj = VersionComparison.objects.create(
                old_name=sanitize_filename(f_old.name), new_name=sanitize_filename(f_new.name),
                similarity=result['similarity'], added=result['added'], removed=result['removed'],
                modified=result['modified'], unchanged=result['unchanged'],
                old_words=result['old_words'], new_words=result['new_words'],
                changes=result['changes'],
            )
            ctx.update(result=result, obj=obj, recent=VersionComparison.objects.all()[:5])
        except ValueError as exc:
            ctx['error'] = str(exc)
        except Exception:
            logger.exception('Evolution tracker failed')
            ctx['error'] = 'Could not read one of the files. Please try another file.'
    return render(request, 'evolution.html', ctx)


def evolution_detail(request, pk):
    obj = get_object_or_404(VersionComparison, pk=pk)
    result = {
        'similarity': obj.similarity, 'added': obj.added, 'removed': obj.removed,
        'modified': obj.modified, 'unchanged': obj.unchanged,
        'old_words': obj.old_words, 'new_words': obj.new_words,
        'word_delta': obj.new_words - obj.old_words,
        'total_changes': obj.added + obj.removed + obj.modified, 'changes': obj.changes,
    }
    return render(request, 'evolution.html', {
        'result': result, 'obj': obj, 'recent': VersionComparison.objects.all()[:5],
    })


@require_http_methods(['GET', 'POST'])
def source_recommendation(request):
    ctx = {'recent': RecommendationHistory.objects.all()[:5]}
    if request.method == 'POST':
        pasted = (request.POST.get('text') or '').strip()
        file = request.FILES.get('document')
        try:
            if file:
                text, name = _read(file), sanitize_filename(file.name)
            elif pasted:
                text, name = pasted, 'Pasted text'
            else:
                raise ValueError('Upload a document or paste some text.')
            keywords, papers, error = recommender.recommend_sources(text)
            if papers:
                RecommendationHistory.objects.create(source_name=name, keywords=keywords, papers=papers)
            ctx.update(keywords=keywords, papers=papers, error=error, doc_name=name,
                       recent=RecommendationHistory.objects.all()[:5])
        except ValueError as exc:
            ctx['error'] = str(exc)
        except Exception:
            logger.exception('Recommendation failed')
            ctx['error'] = 'Could not process the document. Please try again.'
    return render(request, 'recommendations.html', ctx)


def _passport_ctx(request, obj, **extra):
    verify_url = request.build_absolute_uri(reverse('passport_verify', args=[obj.token]))
    return {'p': obj, 'verify_url': verify_url, 'qr': passport.qr_svg_data_uri(verify_url), **extra}


@require_http_methods(['GET', 'POST'])
def passport_issue(request):
    ctx = {'recent': IntegrityPassport.objects.all()[:5]}
    if request.method == 'POST':
        file = request.FILES.get('document')
        try:
            validate_upload(file)
            digest, size = passport.sha256_of(file)
            existing = IntegrityPassport.objects.filter(sha256=digest).first()
            if existing:
                obj, reused = existing, True
            else:
                from django.utils import timezone
                pid, name = passport.new_passport_id(), sanitize_filename(file.name)
                issued = timezone.now()
                obj = IntegrityPassport.objects.create(
                    passport_id=pid, filename=name, sha256=digest, size_bytes=size,
                    token=passport.make_token(pid, digest, name, issued.isoformat()),
                )
                reused = False
            ctx.update(_passport_ctx(request, obj, reused=reused))
            ctx['recent'] = IntegrityPassport.objects.all()[:5]
        except ValueError as exc:
            ctx['error'] = str(exc)
    return render(request, 'passport.html', ctx)


def passport_view(request, passport_id):
    obj = get_object_or_404(IntegrityPassport, passport_id=passport_id)
    return render(request, 'passport.html', {
        **_passport_ctx(request, obj), 'recent': IntegrityPassport.objects.all()[:5]})


@require_http_methods(['GET', 'POST'])
def passport_verify(request, token=None):
    """QR target. Validates the signed token; optionally re-hashes an uploaded file."""
    ctx = {}
    token = token or (request.POST.get('token') or '').strip()
    payload = passport.read_token(token) if token else None
    if request.method == 'POST' and not token:
        # lookup by ID
        pid = (request.POST.get('passport_id') or '').strip().upper()
        obj = IntegrityPassport.objects.filter(passport_id=pid).first()
        if obj:
            token = obj.token
            payload = passport.read_token(token)
        else:
            ctx['error'] = 'No passport found with that ID.'
    if token:
        ctx['token'] = token
        if payload:
            ctx.update(valid=True, payload=payload)
            file = request.FILES.get('document') if request.method == 'POST' else None
            if file:
                try:
                    validate_upload(file)
                    digest, _ = passport.sha256_of(file)
                    ctx['file_checked'] = True
                    ctx['file_match'] = (digest == payload['h'])
                    ctx['file_hash'] = digest
                except ValueError as exc:
                    ctx['error'] = str(exc)
        else:
            ctx['valid'] = False
    return render(request, 'passport_verify.html', ctx)


def dashboard(request):
    ev = VersionComparison.objects.all()
    ctx = {
        'counts': {
            'comparisons': ComparisonHistory.objects.count(),
            'internet': InternetCheckHistory.objects.count(),
            'versions': ev.count(),
            'recs': RecommendationHistory.objects.count(),
            'passports': IntegrityPassport.objects.count(),
        },
        'avg_similarity': round(ComparisonHistory.objects.aggregate(a=Avg('similarity_percentage'))['a'] or 0, 1),
        'recent_versions': ev[:5],
        'recent_passports': IntegrityPassport.objects.all()[:5],
        'recent_recs': RecommendationHistory.objects.all()[:5],
        'chart_versions': [
            {'label': f'{v.old_name[:14]}→{v.new_name[:14]}', 'sim': v.similarity}
            for v in reversed(list(ev[:8]))
        ],
        'totals_changes': {
            'added': sum(v.added for v in ev[:50]),
            'removed': sum(v.removed for v in ev[:50]),
            'modified': sum(v.modified for v in ev[:50]),
        },
    }
    return render(request, 'dashboard.html', ctx)
