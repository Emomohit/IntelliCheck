

"""AI-generated content pattern analysis for IntelliCheck."""

import json
import logging

from .gemini_service import (
    _get_client,
    _create_interaction,
    _extract_output_text,
    GeminiError,
)

logger = logging.getLogger(__name__)

MIN_TEXT_LENGTH = 150
MAX_TEXT_LENGTH = 18000

AI_DETECTION_SCHEMA = {
    "type": "object",
    "properties": {
        "ai_likelihood_score": {
            "type": "integer",
            "minimum": 0,
            "maximum": 100
        },
        "classification": {
            "type": "string",
            "enum": ["AI-like", "Human-like", "Mixed", "Inconclusive"]
        },
        "summary": {"type": "string"},
        "indicators": {
            "type": "array",
            "items": {"type": "string"}
        },
        "segments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "ai_likelihood": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 100
                    },
                    "indicators": {
                        "type": "array",
                        "items": {"type": "string"}
                    }
                },
                "required": ["text", "ai_likelihood", "indicators"]
            }
        }
    },
    "required": [
        "ai_likelihood_score",
        "classification",
        "summary",
        "indicators",
        "segments"
    ]
}


def detect_ai_content(document_text, client=None):
    """Analyze linguistic patterns that may be associated with AI-assisted writing."""

    if not isinstance(document_text, str):
        raise ValueError("Please provide valid document text.")

    document_text = document_text.strip()

    if len(document_text) < MIN_TEXT_LENGTH:
        raise ValueError(
            "Document must contain at least 150 characters."
        )

    if len(document_text) > MAX_TEXT_LENGTH:
        raise ValueError(
            "Document exceeds the 18,000-character analysis limit."
        )

    client = client or _get_client()

    prompt = f"""
You are an academic writing analysis assistant.

Analyze the following document for linguistic patterns that may be
associated with AI-assisted or human-written text.

Analyze:
1. Repetitive sentence structures.
2. Generic and formulaic expressions.
3. Sentence rhythm and structural consistency.
4. Repeated transitions.
5. Specific contextual details and personal observations.
6. Variation in writing style.

Rules:
- Do not claim to identify the actual author.
- Do not treat polished grammar as proof of AI usage.
- Do not assume that formal academic writing is AI-generated.
- Do not invent evidence.
- Score is a heuristic indicator, NOT a calibrated probability.
- Explain uncertainty.
- Assess sentences individually.
- Do not label an entire document AI-generated from style alone.
- Return exact sentence excerpts from the document.

Return JSON matching the required schema.

DOCUMENT:
{document_text}
"""

    try:
        interaction = _create_interaction(
            client,
            input=prompt,
            generation_config={"thinking_level": "low"},
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": AI_DETECTION_SCHEMA,
            },
        )

        raw = (_extract_output_text(interaction) or "").strip()

        if raw.startswith("```"):
            raw = raw.strip("`").lstrip("json").strip()

        data = json.loads(raw)

        score = data["ai_likelihood_score"]

        if isinstance(score, bool) or not isinstance(score, (int, float)):
            raise ValueError("Invalid score.")

        score = max(0, min(100, round(score)))

        classification = data["classification"]

        if classification not in (
            "AI-like", "Human-like", "Mixed", "Inconclusive"
        ):
            raise ValueError("Invalid classification.")

        segments = []

        for item in data.get("segments", [])[:100]:
            if not isinstance(item, dict):
                continue

            sentence_score = item.get("ai_likelihood", 0)

            if isinstance(sentence_score, bool) or not isinstance(
                sentence_score, (int, float)
            ):
                continue

            segments.append({
                "text": str(item.get("text", ""))[:1500],
                "ai_likelihood": max(
                    0, min(100, round(sentence_score))
                ),
                "indicators": [
                    str(x)[:200]
                    for x in item.get("indicators", [])[:5]
                ],
            })

        return {
            "ai_likelihood_score": score,
            "classification": classification,
            "summary": str(data.get("summary", ""))[:1500],
            "indicators": [
                str(x)[:250]
                for x in data.get("indicators", [])[:10]
            ],
            "segments": segments,
            "limitations": [
                "This is probabilistic linguistic analysis, not proof of authorship.",
                "Human-edited AI text may be difficult to distinguish.",
                "Formal academic writing can share patterns with AI-generated text.",
                "Do not use this result alone for academic misconduct decisions."
            ],
        }

    except (GeminiError, ValueError, KeyError):
        raise

    except json.JSONDecodeError:
        raise GeminiError(
            "AI detection returned an unreadable response.",
            kind="parse"
        )

    except Exception:
        logger.exception("AI content detection failed.")
        raise GeminiError(
            "AI content analysis failed. Please try again.",
            kind="analysis_error"
        )
