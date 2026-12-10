
import logging
import os
import re
import requests
from io import BytesIO
from datetime import datetime, timezone
from xml.sax.saxutils import escape
from .models import ComparisonHistory, InternetCheckHistory
from django.conf import settings
from django.core import signing
from django.shortcuts import render, get_object_or_404
from django.http import HttpResponse
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from reportlab.lib.pagesizes import A4
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle
)
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib import colors

from .utils import extract_text, validate_upload, sanitize_filename
from .internet_check import run_internet_check
from .similarity import compare_texts
from . import gemini_service
from .gemini_service import GeminiError
from .ai_detector import detect_ai_content
from .citation_checker import verify_citations

logger = logging.getLogger(__name__)
_XML_INVALID_RE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]')

def home(request):
    return render(request, 'home.html')


def _compare_documents_service(text1, text2):
    """Call FastAPI over HTTP locally, or in-process on Vercel serverless."""
    fastapi_url = getattr(settings, 'FASTAPI_URL', '')
    if not fastapi_url and os.getenv('VERCEL'):
        return compare_texts(text1, text2)

    target_url = fastapi_url or 'http://127.0.0.1:8001/compare'
    response = requests.post(
        target_url,
        json={
            'document1': text1,
            'document2': text2
        },
        timeout=60
    )
    try:
        response.raise_for_status()
    except requests.HTTPError as exc:
        if 400 <= response.status_code < 500:
            detail = None
            try:
                detail = response.json().get('detail')
            except ValueError:
                detail = None
            raise ValueError(detail or "Documents do not contain enough meaningful text.") from exc
        raise
    return response.json()


@require_http_methods(["GET", "POST"])
def plagiarism_check(request):
    similarity_percentage = None
    sentence_matches = []
    error = None

    if request.method == 'POST':
        file1 = request.FILES.get('document1')
        file2 = request.FILES.get('document2')

        if not file1 or not file2:
            error = "Please upload both documents."

        else:
            try:
                validate_upload(file1)
                validate_upload(file2)

                text1 = extract_text(file1)
                text2 = extract_text(file2)

                if not text1.strip() or not text2.strip():
                    error = "One or both documents contain no readable text."

                else:
                    result = _compare_documents_service(text1, text2)

                    similarity_percentage = float(result.get('similarity_percentage'))
                    sentence_matches = result.get('sentence_matches') or []

                    ComparisonHistory.objects.create(
                        document1_name=sanitize_filename(file1.name),
                        document2_name=sanitize_filename(file2.name),
                        similarity_percentage=similarity_percentage,
                        total_matches=len(sentence_matches),
                    )

            except requests.RequestException:
                error = "Could not connect to FastAPI. Check whether the API server is running."

            except ValueError as e:
                error = str(e)

            except Exception as e:
                logger.error("Document comparison failed: %s", type(e).__name__)
                error = "Document processing failed. Please check that the files are valid and try again."

    return render(request, 'check.html', {
        'similarity_percentage': similarity_percentage,
        'sentence_matches': sentence_matches,
        'error': error,
        'max_upload_mb': settings.MAX_UPLOAD_SIZE_MB,
    })


def download_report(request):
    if request.method != 'POST':
        return HttpResponse("Invalid request.", status=405)

    try:
        similarity = float(request.POST.get('similarity_percentage'))
        total_matches = int(request.POST.get('total_matches', 0))

        if not 0 <= similarity <= 100 or total_matches < 0:
            raise ValueError("Invalid report data")

        buffer = BytesIO()

        pdf = SimpleDocTemplate(
            buffer,
            pagesize=A4,
            rightMargin=40,
            leftMargin=40,
            topMargin=40,
            bottomMargin=40
        )

        styles = getSampleStyleSheet()
        content = []

        content.append(Paragraph(
            "<b>IntelliCheck - Plagiarism Report</b>",
            styles['Title']
        ))

        content.append(Spacer(1, 20))

        content.append(Paragraph(
            f"Report Generated: {datetime.now().strftime('%d-%m-%Y %H:%M:%S')}",
            styles['Normal']
        ))

        content.append(Spacer(1, 20))

        content.append(Paragraph(
            "<b>Document Comparison Summary</b>",
            styles['Heading2']
        ))

        content.append(Spacer(1, 10))

        status = (
            "High Similarity"
            if similarity >= 70
            else "Moderate Similarity"
            if similarity >= 30
            else "Low Similarity"
        )

        summary_data = [
            ["Metric", "Result"],
            ["Overall Similarity", f"{similarity}%"],
            ["Similarity Status", status],
            ["Total Sentence Matches", str(total_matches)]
        ]

        summary_table = Table(
            summary_data,
            colWidths=[220, 220]
        )

        summary_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#243b55')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('PADDING', (0, 0), (-1, -1), 10),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE')
        ]))

        content.append(summary_table)
        content.append(Spacer(1, 25))

        content.append(Paragraph(
            "<b>Sentence-Level Matches</b>",
            styles['Heading2']
        ))

        matches = request.POST.getlist('matches')

        if matches:
            for index, match in enumerate(matches, start=1):
                content.append(Paragraph(
                    f"<b>Match {index}:</b> {_p(match)}",
                    styles['Normal']
                ))
                content.append(Spacer(1, 10))
        else:
            content.append(Paragraph(
                "No sentence-level matches found.",
                styles['Normal']
            ))

        content.append(Spacer(1, 25))

        content.append(Paragraph(
            "Generated by IntelliCheck - AI Powered Document Similarity Detection System",
            styles['Italic']
        ))

        pdf.build(content)

        buffer.seek(0)

        response = HttpResponse(
            buffer.getvalue(),
            content_type='application/pdf'
        )

        response['Content-Disposition'] = (
            'attachment; filename="IntelliCheck_Report.pdf"'
        )

        return response

    except (ValueError, TypeError):
        return HttpResponse("Invalid report data.", status=400)

@require_GET
def comparison_history(request):
    history = ComparisonHistory.objects.all()

    return render(request, 'history.html', {
        'history': history
    })

def _build_source_dna(matches):
    """Build possible source-origin connections from detected matching passages.

    This maps discovered matches; it does not prove original authorship.
    """
    source_dna = []
    for index, match in enumerate(matches or [], start=1):
        url = _safe_http_url(match.get('url'))
        if not url:
            continue
        source_dna.append({
            'id': index,
            'document_excerpt': match.get('document_excerpt', ''),
            'source_excerpt': match.get('source_excerpt', ''),
            'source_title': match.get('title', ''),
            'source_url': url,
            'domain': match.get('domain', ''),
            'classification': match.get('classification', ''),
            'classification_label': match.get('classification_label', ''),
            'confidence': match.get('confidence', 0),
            'overlap': match.get('overlap', 0),
            'words': match.get('words', 0),
            'explanation': match.get('explanation', ''),
        })
    return source_dna


@require_http_methods(["GET", "POST"])
def internet_plagiarism_check(request):
    result = None
    error = None
    record_id = None
    report_token = None

    if request.method == 'POST':
        file = request.FILES.get('document')

        if not file:
            error = "Please upload a document."

        else:
            filename = sanitize_filename(file.name)
            try:
                validate_upload(file)
                text = extract_text(file)

                result = run_internet_check(text, filename)
                result['source_dna'] = _build_source_dna(result.get('matches', []))

                details = {
                    'exact_words': result['exact_words'],
                    'near_exact_words': result['near_exact_words'],
                    'excerpts_searched': result['excerpts_searched'],
                    'sources_discovered': result['sources_discovered'],
                    'sources_checked_list': result['sources_checked'],
                    'sources_skipped': len(result['sources_skipped']),
                    'ai_classification_used': result['ai_classification_used'],
                    'search_provider': result.get('search_provider', ''),
                    'warnings': result['warnings'],
                }

                record = InternetCheckHistory.objects.create(
                    document_name=filename,
                    estimated_percentage=result['estimated_percentage'],
                    exact_percentage=result['exact_percentage'],
                    paraphrased_percentage=result['paraphrased_percentage'],
                    total_words=result['total_words'],
                    matched_words=result['matched_words'],
                    paraphrased_words=result['paraphrased_words'],
                    sources_checked=len(result['sources_checked']),
                    matching_sources_count=len(result['matching_sources']),
                    sources=result['matching_sources'],
                    matches=result['matches'],
                    details=details,
                    model_name=result['model'][:100],
                )
                record_id = record.id
                report_token = signing.dumps(
                    {
                        'pk': record.id,
                        'document_name': record.document_name,
                        'created_at': record.created_at.astimezone(timezone.utc).strftime('%d-%m-%Y %H:%M'),
                        'estimated_percentage': record.estimated_percentage,
                        'exact_percentage': record.exact_percentage,
                        'paraphrased_percentage': record.paraphrased_percentage,
                        'total_words': record.total_words,
                        'matched_words': record.matched_words,
                        'paraphrased_words': record.paraphrased_words,
                        'sources_checked': record.sources_checked,
                        'matching_sources_count': record.matching_sources_count,
                        'sources': record.sources,
                        'matches': record.matches,
                        'details': details,
                        'model_name': record.model_name,
                    },
                    salt='internet-report',
                    compress=True,
                )

            except GeminiError as e:
                error = e.user_message

            except ValueError as e:
                error = str(e)

            except Exception as e:
                logger.error("Internet check failed: %s", type(e).__name__)
                error = "Something went wrong while checking the document. Please try again."

    return render(request, 'internet_check.html', {
        'result': result,
        'error': error,
        'record_id': record_id,
        'report_token': report_token,
        'gemini_configured': gemini_service.is_configured(),
        'cse_configured': gemini_service.is_cse_configured(),
        'max_upload_mb': settings.MAX_UPLOAD_SIZE_MB,
    })


@require_GET
def internet_check_history(request):
    history = InternetCheckHistory.objects.all()
    for item in history:
        item.safe_sources = [
            {**s, 'safe_url': _safe_http_url(s.get('url'))}
            for s in (item.sources or [])
        ]
    return render(request, 'internet_history.html', {'history': history})


def _p(text):
    """Escape text for ReportLab Paragraph markup, stripping XML-invalid control chars."""
    cleaned = _XML_INVALID_RE.sub('', str(text or ''))
    return escape(cleaned, {'"': '&quot;'})


def _safe_http_url(url):
    text = str(url or '').strip()
    return text if text.startswith(('http://', 'https://')) else ''


def _pdf_link(url):
    safe = _safe_http_url(url)
    if not safe:
        return _p(url)
    escaped = _p(safe)
    return f'<link href="{escaped}" color="blue">{escaped}</link>'


def _build_internet_report_pdf(data, filename):
    details = data.get('details') or {}

    buffer = BytesIO()
    pdf = SimpleDocTemplate(
        buffer, pagesize=A4,
        rightMargin=40, leftMargin=40, topMargin=40, bottomMargin=40,
        title="IntelliCheck Internet Plagiarism Report",
    )
    styles = getSampleStyleSheet()
    small = styles['Normal'].clone('small', fontSize=8.5, leading=11)
    navy = colors.HexColor('#101b3d')
    content = []

    content.append(Paragraph("<b>IntelliCheck - Internet Plagiarism Report</b>", styles['Title']))
    content.append(Paragraph(
        f"Report generated: {datetime.now().strftime('%d-%m-%Y %H:%M:%S')}<br/>"
        f"Check performed: {_p(data.get('created_at'))} (UTC)<br/>"
        f"Document: {_p(data.get('document_name'))}",
        styles['Normal']
    ))
    content.append(Spacer(1, 16))

    content.append(Paragraph("<b>Summary</b>", styles['Heading2']))
    summary = [
        ["Metric", "Result"],
        ["Estimated plagiarism (all matches)", f"{data.get('estimated_percentage', 0)}%"],
        ["Exact / near-exact matched content", f"{data.get('exact_percentage', 0)}%"],
        ["Paraphrased similarity", f"{data.get('paraphrased_percentage', 0)}%"],
        ["Words checked", str(data.get('total_words', 0))],
        ["Matched words (exact + near-exact)", str(data.get('matched_words', 0))],
        ["Paraphrased words", str(data.get('paraphrased_words', 0))],
        ["Excerpts searched on the web", str(details.get('excerpts_searched', '-'))],
        ["Sources discovered / fetched and compared", f"{details.get('sources_discovered', '-')} / {data.get('sources_checked', 0)}"],
        ["Sources with matches", str(data.get('matching_sources_count', 0))],
    ]
    table = Table(summary, colWidths=[270, 200])
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), navy),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('PADDING', (0, 0), (-1, -1), 7),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    ]))
    content.append(table)
    content.append(Spacer(1, 16))

    sources = data.get('sources') or []
    content.append(Paragraph("<b>Matching Sources</b>", styles['Heading2']))
    if sources:
        for i, s in enumerate(sources, start=1):
            content.append(Paragraph(
                f"<b>{i}. {_p(s.get('title'))}</b> ({_p(s.get('domain'))})<br/>"
                f"{_pdf_link(s.get('url'))}<br/>"
                f"Matched words: {_p(s.get('matched_words'))} in {_p(s.get('match_count'))} passage(s)",
                small
            ))
            content.append(Spacer(1, 6))
    else:
        content.append(Paragraph("No matching source found in the sources checked.", styles['Normal']))
    content.append(Spacer(1, 12))

    matches = data.get('matches') or []
    content.append(Paragraph("<b>Matching Passages</b>", styles['Heading2']))
    if matches:
        for i, m in enumerate(matches, start=1):
            content.append(Paragraph(
                f"<b>Match {i}: {_p(m.get('classification_label'))}</b> "
                f"- confidence {_p(m.get('confidence'))}%, text overlap {_p(m.get('overlap'))}%",
                styles['Normal']
            ))
            content.append(Paragraph(f"<b>Document:</b> {_p(m.get('document_excerpt'))}", small))
            content.append(Paragraph(f"<b>Source:</b> {_p(m.get('source_excerpt'))}", small))
            content.append(Paragraph(
                f"<b>Source URL:</b> {_pdf_link(m.get('url'))}", small
            ))
            content.append(Paragraph(f"<b>Explanation:</b> {_p(m.get('explanation'))}", small))
            content.append(Spacer(1, 10))
    else:
        content.append(Paragraph("No matching passages found in the sources checked.", styles['Normal']))

    warnings = details.get('warnings') or []
    if warnings:
        content.append(Paragraph("<b>Notes</b>", styles['Heading2']))
        for w in warnings:
            content.append(Paragraph(f"- {_p(w)}", small))
        content.append(Spacer(1, 10))

    content.append(Spacer(1, 10))
    content.append(Paragraph("<b>Disclaimer</b>", styles['Heading2']))
    content.append(Paragraph(
        "This is an estimate based only on publicly discoverable web pages that were found "
        "through public web search (Gemini Google Search grounding or configured search provider) "
        "for selected excerpts of the document and "
        "that could be accessed in accordance with robots.txt and access restrictions. It is not "
        "a complete or exhaustive scan of the internet, and pages that are private, paywalled, "
        "not indexed or not found are not included. A low score does not guarantee originality, "
        "and matches (including properly quoted and cited text) should be reviewed by a person. "
        f"Model used for classification: {_p(data.get('model_name'))}.",
        small
    ))
    content.append(Spacer(1, 12))
    content.append(Paragraph(
        "Generated by IntelliCheck - AI Powered Plagiarism and Document Similarity Detection System",
        styles['Italic']
    ))

    pdf.build(content)
    buffer.seek(0)

    response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


@require_GET
def internet_report(request, pk):
    record = get_object_or_404(InternetCheckHistory, pk=pk)
    data = {
        'document_name': record.document_name,
        'created_at': record.created_at.strftime('%d-%m-%Y %H:%M'),
        'estimated_percentage': record.estimated_percentage,
        'exact_percentage': record.exact_percentage,
        'paraphrased_percentage': record.paraphrased_percentage,
        'total_words': record.total_words,
        'matched_words': record.matched_words,
        'paraphrased_words': record.paraphrased_words,
        'sources_checked': record.sources_checked,
        'matching_sources_count': record.matching_sources_count,
        'sources': record.sources,
        'matches': record.matches,
        'details': record.details,
        'model_name': record.model_name,
    }
    return _build_internet_report_pdf(data, f"IntelliCheck_Internet_Report_{record.pk}.pdf")


@require_POST
def internet_report_download(request):
    token = request.POST.get('report_token') or ''
    try:
        data = signing.loads(token, salt='internet-report', max_age=86400)
        if not isinstance(data, dict):
            raise ValueError("Invalid report payload")
    except (signing.BadSignature, ValueError, TypeError):
        return HttpResponse("Report link expired or invalid. Please re-run the check.", status=400)

    pk = data.get('pk')
    suffix = f"_{int(pk)}" if isinstance(pk, int) else ""
    return _build_internet_report_pdf(data, f"IntelliCheck_Internet_Report{suffix}.pdf")


@require_http_methods(["GET", "POST"])
def originality_improver(request):
    result = None
    error = None
    passage = ""
    context = ""

    if request.method == "POST":
        passage = request.POST.get("passage", "").strip()
        context = request.POST.get("context", "").strip()

        if not passage:
            error = "Please enter a passage to improve."
        elif len(passage) > 12000:
            error = "Passage is too long. Maximum 12,000 characters allowed."
        else:
            try:
                result = gemini_service.improve_passage(
                    passage=passage,
                    context=context,
                )
            except GeminiError as e:
                error = e.user_message
            except Exception as e:
                logger.error("Originality improvement failed: %s", type(e).__name__)
                error = "Could not improve this passage. Please try again."

    return render(request, "originality_improver.html", {
        "result": result,
        "error": error,
        "passage": passage,
        "context": context,
        "gemini_configured": gemini_service.is_configured(),
    })


@require_http_methods(["GET", "POST"])
def ai_detection(request):
    result = None
    error = None
    filename = ""

    if request.method == "POST":
        file = request.FILES.get("document")

        if not file:
            error = "Please upload a document."
        else:
            filename = sanitize_filename(file.name)
            try:
                validate_upload(file)
                text = extract_text(file)

                if not text.strip():
                    error = "The uploaded document contains no readable text."
                elif len(text.strip()) < 150:
                    error = "Please upload a document containing at least 150 characters."
                else:
                    result = detect_ai_content(text)
            except GeminiError as e:
                error = e.user_message
            except ValueError as e:
                error = str(e)
            except Exception as e:
                logger.error("AI content detection failed: %s", type(e).__name__)
                error = "AI detection failed. Please try again."

    return render(request, "ai_detection.html", {
        "result": result,
        "error": error,
        "filename": filename,
        "gemini_configured": gemini_service.is_configured(),
        "max_upload_mb": settings.MAX_UPLOAD_SIZE_MB,
    })


@require_http_methods(["GET", "POST"])
def citation_verification(request):
    result = None
    error = None
    filename = ""

    if request.method == "POST":
        file = request.FILES.get("document")

        if not file:
            error = "Please upload a document."
        else:
            filename = sanitize_filename(file.name)
            try:
                validate_upload(file)
                text = extract_text(file)

                if not text.strip():
                    error = "The uploaded document contains no readable text."
                elif len(text.strip()) < 100:
                    error = "Please upload a document containing at least 100 characters."
                else:
                    result = verify_citations(text)
            except ValueError as e:
                error = str(e)
            except Exception as e:
                logger.error("Citation verification failed: %s", type(e).__name__)
                error = "Citation verification failed. Please try again."

    return render(request, "citation_verification.html", {
        "result": result,
        "error": error,
        "filename": filename,
        "max_upload_mb": settings.MAX_UPLOAD_SIZE_MB,
    })

