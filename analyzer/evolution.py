"""Document Evolution Tracker: sentence-level version comparison."""
import difflib
import html
import re

_SENT_RE = re.compile(r'(?<=[.!?])\s+|\n+')
_WORD_RE = re.compile(r'\S+')


def split_sentences(text):
    parts = [re.sub(r'\s+', ' ', p).strip() for p in _SENT_RE.split(text or '')]
    return [p for p in parts if p]


def word_count(text):
    return len(_WORD_RE.findall(text or ''))


def _inline_diff(old, new):
    """Return (old_html, new_html) with changed words wrapped in <del>/<ins>."""
    a, b = old.split(), new.split()
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    out_a, out_b = [], []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        ea = html.escape(' '.join(a[i1:i2]))
        eb = html.escape(' '.join(b[j1:j2]))
        if tag == 'equal':
            out_a.append(ea)
            out_b.append(eb)
        else:
            if ea:
                out_a.append(f'<del>{ea}</del>')
            if eb:
                out_b.append(f'<ins>{eb}</ins>')
    return ' '.join(out_a), ' '.join(out_b)


def compare_versions(old_text, new_text, max_changes=500):
    """Compare two versions and return stats plus an ordered change list."""
    old_s, new_s = split_sentences(old_text), split_sentences(new_text)
    sm = difflib.SequenceMatcher(None, old_s, new_s, autojunk=False)

    changes = []
    added = removed = modified = unchanged = 0

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == 'equal':
            unchanged += i2 - i1
            continue
        olds, news = old_s[i1:i2], new_s[j1:j2]
        if tag == 'delete':
            for s in olds:
                removed += 1
                changes.append({'type': 'removed', 'old': html.escape(s), 'new': ''})
        elif tag == 'insert':
            for s in news:
                added += 1
                changes.append({'type': 'added', 'old': '', 'new': html.escape(s)})
        else:  # replace: pair sentences up, remainder is add/remove
            pairs = min(len(olds), len(news))
            for k in range(pairs):
                oh, nh = _inline_diff(olds[k], news[k])
                modified += 1
                changes.append({'type': 'modified', 'old': oh, 'new': nh})
            for s in olds[pairs:]:
                removed += 1
                changes.append({'type': 'removed', 'old': html.escape(s), 'new': ''})
            for s in news[pairs:]:
                added += 1
                changes.append({'type': 'added', 'old': '', 'new': html.escape(s)})

    old_words, new_words = word_count(old_text), word_count(new_text)
    similarity = round(
        difflib.SequenceMatcher(None, (old_text or '').split(), (new_text or '').split(),
                                autojunk=False).ratio() * 100, 2
    ) if (old_text or new_text) else 100.0

    return {
        'similarity': similarity,
        'added': added,
        'removed': removed,
        'modified': modified,
        'unchanged': unchanged,
        'old_words': old_words,
        'new_words': new_words,
        'word_delta': new_words - old_words,
        'total_changes': added + removed + modified,
        'truncated': len(changes) > max_changes,
        'changes': changes[:max_changes],
    }
