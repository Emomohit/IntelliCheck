"""Pure-Python TF-IDF and cosine similarity utilities.

Matches scikit-learn's TfidfVectorizer (smooth IDF, L2 normalization, optional
sublinear TF and n-grams) and cosine_similarity without heavy native dependencies
like NumPy/SciPy, keeping serverless deployments fast and lightweight.
"""

import math
import re
from collections import Counter

ENGLISH_STOP_WORDS = frozenset([
    "a", "about", "above", "across", "after", "afterwards", "again", "against",
    "all", "almost", "alone", "along", "already", "also", "although", "always",
    "am", "among", "amongst", "amoungst", "amount", "an", "and", "another",
    "any", "anyhow", "anyone", "anything", "anyway", "anywhere", "are",
    "around", "as", "at", "back", "be", "became", "because", "become",
    "becomes", "becoming", "been", "before", "beforehand", "behind", "being",
    "below", "beside", "besides", "between", "beyond", "bill", "both",
    "bottom", "but", "by", "call", "can", "cannot", "cant", "co", "con",
    "could", "couldnt", "cry", "de", "describe", "detail", "do", "done",
    "down", "due", "during", "each", "eg", "eight", "either", "eleven", "else",
    "elsewhere", "empty", "enough", "etc", "even", "ever", "every", "everyone",
    "everything", "everywhere", "except", "few", "fifteen", "fifty", "fill",
    "find", "fire", "first", "five", "for", "former", "formerly", "forty",
    "found", "four", "from", "front", "full", "further", "get", "give", "go",
    "had", "has", "hasnt", "have", "he", "hence", "her", "here", "hereafter",
    "hereby", "herein", "hereupon", "hers", "herself", "him", "himself", "his",
    "how", "however", "hundred", "i", "ie", "if", "in", "inc", "indeed",
    "interest", "into", "is", "it", "its", "itself", "keep", "last", "latter",
    "latterly", "least", "less", "ltd", "made", "many", "may", "me",
    "meanwhile", "might", "mill", "mine", "more", "moreover", "most", "mostly",
    "move", "much", "must", "my", "myself", "name", "namely", "neither",
    "never", "nevertheless", "next", "nine", "no", "nobody", "none", "noone",
    "nor", "not", "nothing", "now", "nowhere", "of", "off", "often", "on",
    "once", "one", "only", "onto", "or", "other", "others", "otherwise", "our",
    "ours", "ourselves", "out", "over", "own", "part", "per", "perhaps",
    "please", "put", "rather", "re", "same", "see", "seem", "seemed",
    "seeming", "seems", "serious", "several", "she", "should", "show", "side",
    "since", "sincere", "six", "sixty", "so", "some", "somehow", "someone",
    "something", "sometime", "sometimes", "somewhere", "still", "such",
    "system", "take", "ten", "than", "that", "the", "their", "them",
    "themselves", "then", "thence", "there", "thereafter", "thereby",
    "therefore", "therein", "thereupon", "these", "they", "thick", "thin",
    "third", "this", "those", "though", "three", "through", "throughout",
    "thru", "thus", "to", "together", "too", "top", "toward", "towards",
    "twelve", "twenty", "two", "un", "under", "until", "up", "upon", "us",
    "very", "via", "was", "we", "well", "were", "what", "whatever", "when",
    "whence", "whenever", "where", "whereafter", "whereas", "whereby",
    "wherein", "whereupon", "wherever", "whether", "which", "while", "whither",
    "who", "whoever", "whole", "whom", "whose", "why", "will", "with",
    "within", "without", "would", "yet", "you", "your", "yours", "yourself",
    "yourselves",
])


class _SimilarityRow(list):
    """List row supporting .argmax() for drop-in compatibility."""

    def argmax(self):
        if not self:
            raise ValueError("attempt to get argmax of an empty sequence")
        return max(range(len(self)), key=self.__getitem__)


class TfidfVectorizer:
    """Lightweight pure-Python TF-IDF vectorizer over sparse dicts."""

    def __init__(
        self,
        *,
        stop_words=None,
        ngram_range=(1, 1),
        sublinear_tf=False,
        token_pattern=r"(?u)\b\w\w+\b",
    ):
        if stop_words == "english":
            self.stop_words = ENGLISH_STOP_WORDS
        elif stop_words is None:
            self.stop_words = None
        else:
            self.stop_words = frozenset(stop_words)
        self.ngram_range = ngram_range
        self.sublinear_tf = sublinear_tf
        self._token_re = re.compile(token_pattern)

    def _extract_terms(self, text):
        tokens = self._token_re.findall((text or "").lower())
        if self.stop_words is not None:
            tokens = [t for t in tokens if t not in self.stop_words]

        min_n, max_n = self.ngram_range
        if min_n == 1 and max_n == 1:
            return tokens

        n_tokens = len(tokens)
        terms = list(tokens) if min_n == 1 else []
        start_n = max(2, min_n) if min_n == 1 else min_n
        for n in range(start_n, min(max_n, n_tokens) + 1):
            for i in range(n_tokens - n + 1):
                terms.append(" ".join(tokens[i:i + n]))
        return terms

    def fit_transform(self, documents):
        docs = list(documents)
        n_docs = len(docs)
        if n_docs == 0:
            raise ValueError("empty vocabulary; perhaps the documents only contain stop words")

        doc_counts = []
        df = Counter()
        for doc in docs:
            counts = Counter(self._extract_terms(doc))
            doc_counts.append(counts)
            for term in counts:
                df[term] += 1

        if not df:
            raise ValueError("empty vocabulary; perhaps the documents only contain stop words")

        idf = {
            term: math.log((1.0 + n_docs) / (1.0 + freq)) + 1.0
            for term, freq in df.items()
        }

        vectors = []
        for counts in doc_counts:
            if not counts:
                vectors.append({})
                continue
            weights = {}
            sq_sum = 0.0
            for term, count in counts.items():
                tf = 1.0 + math.log(count) if self.sublinear_tf else float(count)
                val = tf * idf[term]
                weights[term] = val
                sq_sum += val * val
            norm = math.sqrt(sq_sum)
            if norm > 0.0:
                inv_norm = 1.0 / norm
                for term in weights:
                    weights[term] *= inv_norm
            vectors.append(weights)

        return vectors


def cosine_similarity(vectors_a, vectors_b):
    """Return pairwise cosine similarities for L2-normalized sparse vectors."""
    matrix = []
    for vec_a in vectors_a:
        row = _SimilarityRow()
        if not vec_a:
            row.extend(0.0 for _ in vectors_b)
        else:
            for vec_b in vectors_b:
                if not vec_b:
                    row.append(0.0)
                    continue
                if len(vec_a) > len(vec_b):
                    small, large = vec_b, vec_a
                else:
                    small, large = vec_a, vec_b
                dot = sum(val * large[k] for k, val in small.items() if k in large)
                row.append(min(1.0, max(0.0, dot)))
        matrix.append(row)
    return matrix


def split_sentences(text):
    """Split text into meaningful sentences for pairwise document comparison."""
    raw_sentences = re.split(r'(?<=[.!?])\s+|\n+', text or '')
    cleaned_sentences = []

    for sentence in raw_sentences:
        sentence = re.sub(r'\s+', ' ', sentence.strip())
        words = re.findall(r"[a-zA-Z][a-zA-Z0-9'-]*", sentence.lower())
        if len(words) < 5 or len(sentence) < 25:
            continue
        cleaned_sentences.append(sentence)

    return cleaned_sentences


def compare_texts(document1, document2):
    """Compare two document strings and return overall and sentence-level similarity."""
    if not (document1 or '').strip() or not (document2 or '').strip():
        raise ValueError("Documents do not contain enough meaningful text.")

    try:
        vectorizer = TfidfVectorizer(stop_words="english")
        tfidf_matrix = vectorizer.fit_transform([document1, document2])
        similarity = cosine_similarity(tfidf_matrix[0:1], tfidf_matrix[1:2])[0][0]
    except ValueError:
        raise ValueError("Documents do not contain enough meaningful text.")

    percentage = min(100.0, max(0.0, round(float(similarity) * 100, 2)))

    sentences1 = split_sentences(document1)
    sentences2 = split_sentences(document2)
    sentence_matches = []

    if sentences1 and sentences2:
        try:
            sentence_vectorizer = TfidfVectorizer(
                stop_words="english",
                ngram_range=(1, 2),
                sublinear_tf=True,
            )
            sentence_matrix = sentence_vectorizer.fit_transform(sentences1 + sentences2)
            count1 = len(sentences1)
            similarity_matrix = cosine_similarity(
                sentence_matrix[:count1],
                sentence_matrix[count1:],
            )

            possible_matches = []
            for i in range(count1):
                for j in range(len(sentences2)):
                    score = float(similarity_matrix[i][j])
                    if score >= 0.45:
                        possible_matches.append((score, i, j))

            possible_matches.sort(key=lambda item: item[0], reverse=True)
            used_sentences1 = set()
            used_sentences2 = set()

            for score, i, j in possible_matches:
                if i in used_sentences1 or j in used_sentences2:
                    continue
                used_sentences1.add(i)
                used_sentences2.add(j)
                sentence_matches.append({
                    "document1_sentence": sentences1[i],
                    "document2_sentence": sentences2[j],
                    "similarity_percentage": min(100.0, round(score * 100, 2)),
                })
        except ValueError:
            # Sentence slices only contained stop words; keep overall result intact.
            sentence_matches = []

    return {
        "similarity_percentage": percentage,
        "sentence_matches": sentence_matches,
        "total_matches": len(sentence_matches),
        "message": "Document comparison completed successfully",
    }
