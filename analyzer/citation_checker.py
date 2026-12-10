
import re
from collections import Counter


REFERENCE_HEADINGS = re.compile(
    r"^\s*(references|bibliography|works cited|literature cited)\s*:?\s*$",
    re.IGNORECASE
)

YEAR_PATTERN = re.compile(r"\b(?:19|20)\d{2}[a-z]?\b", re.IGNORECASE)

NOTE_PATTERN = re.compile(
    r"^\s*(testing\s+note|test\s+note|important\s*:|note\s*:|disclaimer\s*:)",
    re.IGNORECASE
)

NUMERIC_PATTERN = r"\[(\d+(?:\s*[,–—-]\s*\d+)*)\]"


def _normalize(value):
    return re.sub(r"\s+", " ", value or "").strip().lower()


def _split_document(text):
    """Separate document body from its reference section."""
    lines = text.splitlines()

    for index, line in enumerate(lines):
        if REFERENCE_HEADINGS.match(line.strip()):
            return (
                "\n".join(lines[:index]),
                "\n".join(lines[index + 1:])
            )

    return text, ""


def _extract_author_year_citations(body):
    """Extract common APA-style author-year citations."""
    citations = []
    seen = set()

    for match in re.finditer(r"\(([^()]+)\)", body):
        for part in match.group(1).split(";"):
            part = part.strip()

            if not YEAR_PATTERN.search(part):
                continue

            key = _normalize(part)

            if key not in seen:
                citations.append({
                    "text": f"({part})",
                    "key": key,
                    "type": "author-year",
                })
                seen.add(key)

    narrative_pattern = re.compile(
        r"\b([A-Z][A-Za-z'’-]+)\s*\(((?:19|20)\d{2}[a-z]?)\)"
    )

    for match in narrative_pattern.finditer(body):
        key = _normalize(f"{match.group(1)}, {match.group(2)}")

        if key not in seen:
            citations.append({
                "text": match.group(0),
                "key": key,
                "type": "author-year",
            })
            seen.add(key)

    return citations


def _extract_numeric_citations(body):
    """Extract common IEEE numeric citations."""
    citations = []

    for match in re.finditer(NUMERIC_PATTERN, body):
        content = match.group(1)

        for part in re.split(r"\s*,\s*", content):
            range_match = re.fullmatch(
                r"\s*(\d+)\s*[–—-]\s*(\d+)\s*",
                part
            )

            if range_match:
                start = int(range_match.group(1))
                end = int(range_match.group(2))

                if start <= end and end - start <= 50:
                    numbers = range(start, end + 1)
                else:
                    numbers = [start, end]

            else:
                numbers = re.findall(r"\d+", part)

            for number in numbers:
                citations.append({
                    "text": match.group(0),
                    "key": str(number),
                    "type": "numeric",
                })

    return citations


def _extract_references(reference_text):
    """Extract individual bibliography entries."""
    references = []

    for line in reference_text.splitlines():
        line = line.strip()

        if len(line) < 8 or NOTE_PATTERN.match(line):
            continue

        numeric_match = re.match(r"^\[(\d+)\]", line)

        if numeric_match:
            references.append({
                "text": line,
                "key": numeric_match.group(1),
                "type": "numeric",
            })
            continue

        year_match = YEAR_PATTERN.search(line)

        if year_match:
            before_year = line[:year_match.start()].strip()
            author = re.split(r"[,(]", before_year)[0].strip()

            if author:
                references.append({
                    "text": line,
                    "key": _normalize(author),
                    "year": year_match.group(0).lower(),
                    "type": "author-year",
                })
            else:
                references.append({
                    "text": line,
                    "key": _normalize(line),
                    "type": "unclassified",
                })

        else:
            references.append({
                "text": line,
                "key": _normalize(line),
                "type": "unclassified",
            })

    return references


def _citation_matches_reference(citation, reference):
    """Compare an in-text citation with a bibliography entry."""

    if citation["type"] != reference["type"]:
        return False

    if citation["type"] == "numeric":
        return citation["key"] == reference["key"]

    citation_years = YEAR_PATTERN.findall(citation["key"])
    reference_year = reference.get("year", "")

    citation_author = re.sub(
        r"\b(?:19|20)\d{2}[a-z]?\b",
        "",
        citation["key"]
    ).strip(" ,;")

    reference_author = reference["key"]

    return (
        (citation_author in reference_author
         or reference_author in citation_author)
        and reference_year in citation_years
    )


def _find_duplicate_references(references):
    """Find exact duplicate bibliography entries."""
    groups = {}

    for reference in references:
        key = _normalize(reference["text"])

        if key:
            groups.setdefault(key, []).append(reference["text"])

    return [
        {
            "reference": entries[0],
            "count": len(entries)
        }
        for entries in groups.values()
        if len(entries) > 1
    ]


def _check_incomplete_references(references):
    """Flag entries with potentially missing publication details."""
    incomplete = []

    for reference in references:
        text = reference["text"]
        issues = []

        if reference["type"] == "unclassified":
            issues.append("Author or publication year could not be identified.")

        elif reference["type"] == "author-year":
            year_match = YEAR_PATTERN.search(text)

            if year_match:
                remaining = text[year_match.end():].strip(" .,:;")

                if len(remaining) < 8:
                    issues.append("Publication title or details may be missing.")

                if not re.search(r"[.!?]", text):
                    issues.append("Reference punctuation may be incomplete.")

        elif reference["type"] == "numeric":
            if not YEAR_PATTERN.search(text):
                issues.append("Publication year not detected.")

            if not re.search(r'["“].+?["”]', text):
                issues.append("Article or publication title may be missing.")

            if len(text) < 35:
                issues.append("Publication details appear too short.")

        if issues:
            incomplete.append({
                "reference": text,
                "issues": issues,
            })

    return incomplete


def _check_formatting(references):
    """Identify possible bibliography formatting inconsistencies."""
    issues = []

    types = {reference["type"] for reference in references}

    if "numeric" in types and "author-year" in types:
        issues.append(
            "Both IEEE numeric and APA author-year reference formats "
            "were detected in the same bibliography."
        )

    numeric_refs = [
        reference for reference in references
        if reference["type"] == "numeric"
    ]

    if numeric_refs:
        numbers = [int(reference["key"]) for reference in numeric_refs]

        if len(numbers) != len(set(numbers)):
            issues.append(
                "Duplicate IEEE reference numbers were detected."
            )

        if numbers != sorted(numbers):
            issues.append(
                "IEEE references may not be arranged in numeric order."
            )

    if references and not numeric_refs and "author-year" in types:
        if any(
            re.match(r"^\[\d+\]", reference["text"])
            for reference in references
        ):
            issues.append(
                "Numbered and unnumbered bibliography entries are mixed."
            )

    return issues


def _find_duplicate_citations(body):
    """Identify repeated exact in-text citation occurrences."""
    occurrences = []

    # Parenthetical author-year citations.
    for match in re.finditer(r"\(([^()]+)\)", body):
        content = match.group(1).strip()

        if YEAR_PATTERN.search(content):
            occurrences.append({
                "citation": f"({content})",
                "key": _normalize(content),
            })

    # Narrative citations.
    narrative = re.compile(
        r"\b([A-Z][A-Za-z'’-]+)\s*\(((?:19|20)\d{2}[a-z]?)\)"
    )

    for match in narrative.finditer(body):
        key = _normalize(f"{match.group(1)}, {match.group(2)}")

        occurrences.append({
            "citation": match.group(0),
            "key": key,
        })

    # IEEE citations.
    for match in re.finditer(NUMERIC_PATTERN, body):
        for number in re.findall(r"\d+", match.group(1)):
            occurrences.append({
                "citation": match.group(0),
                "key": f"ieee:{number}",
            })

    counts = Counter(item["key"] for item in occurrences)

    return [
        {
            "citation": item["citation"],
            "count": counts[item["key"]],
        }
        for item in occurrences
        if counts[item["key"]] > 1
    ]


def verify_citations(document_text):
    """
    Verify basic APA author-year and IEEE numeric citations.

    Also performs approximate bibliography quality checks.
    Results require manual academic review.
    """

    if not isinstance(document_text, str):
        raise ValueError("Document text must be valid text.")

    if not document_text.strip():
        raise ValueError("Document is empty.")

    body, reference_text = _split_document(document_text)

    if not reference_text.strip():
        return {
            "citation_style": "Not detected",
            "citations": [],
            "references": [],
            "matched": [],
            "missing_references": [],
            "unused_references": [],
            "unclassified_references": [],
            "total_citations": 0,
            "total_references": 0,
            "duplicate_references": [],
            "incomplete_references": [],
            "formatting_issues": [],
            "duplicate_citations": [],
            "quality_checks": {},
            "warnings": [
                "No References or Bibliography section was detected."
            ],
        }

    numeric_citations = _extract_numeric_citations(body)
    author_citations = _extract_author_year_citations(body)

    references = _extract_references(reference_text)

    numeric_refs = [
        reference for reference in references
        if reference["type"] == "numeric"
    ]

    author_refs = [
        reference for reference in references
        if reference["type"] == "author-year"
    ]

    unclassified = [
        reference for reference in references
        if reference["type"] == "unclassified"
    ]

    if numeric_citations and not author_citations:
        style = "IEEE / Numeric"
        citations = numeric_citations
        comparable_refs = numeric_refs

    elif author_citations and not numeric_citations:
        style = "APA / Author-Year"
        citations = author_citations
        comparable_refs = author_refs

    elif numeric_citations and author_citations:
        style = "Mixed"
        citations = numeric_citations + author_citations
        comparable_refs = numeric_refs + author_refs

    else:
        style = "Not detected"
        citations = []
        comparable_refs = []

    matched = []
    missing = []
    used_reference_indexes = set()

    for citation in citations:
        found_index = None

        for index, reference in enumerate(comparable_refs):
            if _citation_matches_reference(citation, reference):
                found_index = index
                break

        if found_index is not None:
            used_reference_indexes.add(found_index)

            matched.append({
                "citation": citation["text"],
                "reference": comparable_refs[found_index]["text"],
            })

        else:
            missing.append(citation["text"])

    unused = [
        reference["text"]
        for index, reference in enumerate(comparable_refs)
        if index not in used_reference_indexes
    ]

    # Additional quality checks.
    duplicate_references = _find_duplicate_references(references)
    incomplete_references = _check_incomplete_references(references)
    formatting_issues = _check_formatting(references)
    duplicate_citations = _find_duplicate_citations(body)

    warnings = []

    if not citations:
        warnings.append(
            "No supported in-text citation format was detected."
        )

    if unclassified:
        warnings.append(
            "Some reference entries could not be classified automatically."
        )

    if style == "Mixed":
        warnings.append(
            "Both numeric and author-year citations were detected."
        )

    if duplicate_references:
        warnings.append("Duplicate bibliography entries were detected.")

    if incomplete_references:
        warnings.append("Some references may have incomplete publication details.")

    if formatting_issues:
        warnings.extend(formatting_issues)

    if duplicate_citations:
        warnings.append("Repeated in-text citations were detected.")

    warnings.append(
        "Automatic matching and quality checks are approximate. "
        "Always review academic references manually."
    )

    quality_checks = {
        "duplicate_references_count": len(duplicate_references),
        "incomplete_references_count": len(incomplete_references),
        "formatting_issues_count": len(formatting_issues),
        "duplicate_citations_count": len(duplicate_citations),
    }

    return {
        "citation_style": style,
        "citations": citations,
        "references": references,
        "matched": matched,
        "missing_references": missing,
        "unused_references": unused,
        "unclassified_references": unclassified,
        "total_citations": len(citations),
        "total_references": len(references),

        "duplicate_references": duplicate_references,
        "incomplete_references": incomplete_references,
        "formatting_issues": formatting_issues,
        "duplicate_citations": duplicate_citations,
        "quality_checks": quality_checks,

        "warnings": warnings,
    }
