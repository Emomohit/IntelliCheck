
import re

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity


app = FastAPI(
    title="IntelliCheck API",
    description="AI Powered Plagiarism and Document Similarity Detection",
    version="1.1"
)


class DocumentRequest(BaseModel):
    document1: str = Field(min_length=1)
    document2: str = Field(min_length=1)


def split_sentences(text):
    # Split sentences and separate lines
    raw_sentences = re.split(r'(?<=[.!?])\s+|\n+', text)

    cleaned_sentences = []

    for sentence in raw_sentences:
        sentence = sentence.strip()

        # Remove extra spaces
        sentence = re.sub(r'\s+', ' ', sentence)

        # Count meaningful words
        words = re.findall(
            r"[a-zA-Z][a-zA-Z0-9'-]*",
            sentence.lower()
        )

        # Ignore short or meaningless sentences
        if len(words) < 5:
            continue

        if len(sentence) < 25:
            continue

        cleaned_sentences.append(sentence)

    return cleaned_sentences


@app.get("/")
def home():
    return {
        "message": "Welcome to IntelliCheck API",
        "status": "Running successfully"
    }


@app.post("/compare")
def compare_documents(data: DocumentRequest):

    try:
        documents = [
            data.document1,
            data.document2
        ]

        # Overall document similarity
        vectorizer = TfidfVectorizer(
            stop_words="english"
        )

        tfidf_matrix = vectorizer.fit_transform(documents)

        similarity = cosine_similarity(
            tfidf_matrix[0:1],
            tfidf_matrix[1:2]
        )[0][0]

        percentage = round(float(similarity) * 100, 2)

        # Sentence-level comparison
        sentences1 = split_sentences(data.document1)
        sentences2 = split_sentences(data.document2)

        sentence_matches = []

        if sentences1 and sentences2:

            sentence_vectorizer = TfidfVectorizer(
                stop_words="english",
                ngram_range=(1, 2),
                sublinear_tf=True
            )

            all_sentences = sentences1 + sentences2

            sentence_matrix = sentence_vectorizer.fit_transform(
                all_sentences
            )

            count1 = len(sentences1)

            similarity_matrix = cosine_similarity(
                sentence_matrix[:count1],
                sentence_matrix[count1:]
            )

            # Generate all possible sentence pairs
            possible_matches = []

            for i in range(count1):
                for j in range(len(sentences2)):

                    score = float(similarity_matrix[i][j])

                    if score >= 0.45:
                        possible_matches.append(
                            (score, i, j)
                        )

            # Highest similarity pairs first
            possible_matches.sort(
                key=lambda item: item[0],
                reverse=True
            )

            # Avoid matching the same sentence multiple times
            used_sentences1 = set()
            used_sentences2 = set()

            for score, i, j in possible_matches:

                if i in used_sentences1:
                    continue

                if j in used_sentences2:
                    continue

                used_sentences1.add(i)
                used_sentences2.add(j)

                sentence_matches.append({
                    "document1_sentence": sentences1[i],
                    "document2_sentence": sentences2[j],
                    "similarity_percentage": round(
                        score * 100, 2
                    )
                })

        return {
            "similarity_percentage": percentage,
            "sentence_matches": sentence_matches,
            "total_matches": len(sentence_matches),
            "message": "Document comparison completed successfully"
        }

    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Documents do not contain enough meaningful text."
        )
