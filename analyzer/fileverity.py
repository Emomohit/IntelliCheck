
import uuid
import requests

from django.conf import settings


def check_internet_plagiarism(text):

    api_key = settings.FILEVERITY_API_KEY

    if not api_key:
        raise ValueError("Fileverity API key is missing.")

    if len(text.split()) < 50:
        raise ValueError("Text must contain at least 50 words.")

    if len(text) > 30000:
        raise ValueError("Text exceeds the 30000 character limit.")

    url = "https://api.fileverity.com/v1/text/plagiarism"

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Idempotency-Key": str(uuid.uuid4())
    }

    payload = {
        "text": text
    }

    response = requests.post(
        url,
        headers=headers,
        json=payload,
        timeout=120
    )

    response.raise_for_status()

    return response.json()
