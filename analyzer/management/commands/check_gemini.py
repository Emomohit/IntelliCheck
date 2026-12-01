from django.conf import settings
from django.core.management.base import BaseCommand

from analyzer.gemini_service import GeminiError, is_cse_configured, test_connection


class Command(BaseCommand):
    help = "Verify GEMINI_API_KEY, GEMINI_MODEL, and optional Google Search configuration."

    def add_arguments(self, parser):
        parser.add_argument(
            '--search',
            action='store_true',
            help='Also run a small Google Search grounding / Programmable Search test.',
        )

    def handle(self, *args, **options):
        self.stdout.write(f"Configured GEMINI_MODEL: {settings.GEMINI_MODEL}")
        self.stdout.write(f"GEMINI_API_KEY present: {'Yes' if settings.GEMINI_API_KEY else 'No'}")
        self.stdout.write(f"Google Programmable Search configured: {'Yes' if is_cse_configured() else 'No'}")

        try:
            result = test_connection(check_search=options['search'])
        except GeminiError as exc:
            self.stderr.write(self.style.ERROR(f"Connection failed ({exc.kind}): {exc.user_message}"))
            return

        self.stdout.write(self.style.SUCCESS(f"Gemini API reply: {result['reply'] or '(empty)'}"))
        if result['search_status'] is not None:
            self.stdout.write(f"Web search check: {result['search_status']}")
