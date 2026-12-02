"""Pure acceptance environment policy. Never alters measured frames or gate thresholds."""
import math

MAX_ATTEMPTS = 3  # initial attempt + at most two environment retries per load


def hidden_overlaps(events, first_ms, last_ms):
    """Return real hidden intervals overlapping frame production/draw deadline.
    Browser Date.now() and owner sent_ms are on the same local machine.
    No inference from focus alone, rAF gaps alone, or missing ticks alone.
    """
    if not (math.isfinite(first_ms) and math.isfinite(last_ms) and last_ms >= first_ms):
        raise ValueError('invalid owner measurement window')
    if not events or len(events) >= 1000:
        raise ValueError('missing or saturated visibility evidence')
    previous = -math.inf
    hidden = None
    result = []
    end = last_ms + 250  # existing deadline for final canvas draw, not a new tolerance
    if events[0]['at_ms'] > first_ms:
        raise ValueError('visibility trace starts after first measured frame')
    for row in events:
        stamp = row['at_ms']; state = row['state']
        if not math.isfinite(stamp) or stamp < previous or state not in ('visible', 'hidden'):
            raise ValueError('invalid visibility trace')
        previous = stamp
        if state == 'hidden' and hidden is None:
            hidden = stamp
        elif state == 'visible' and hidden is not None:
            a, b = max(hidden, first_ms), min(stamp, end)
            if b > a:
                result.append(dict(start_ms=a, end_ms=b, duration_ms=b-a))
            hidden = None
    if hidden is not None:
        a = max(hidden, first_ms)
        if end > a:
            result.append(dict(start_ms=a, end_ms=end, duration_ms=end-a))
    return result


def classify(receipt_gates, draw_gates, hidden):
    """Independent integrity/owner checks are performed before this function.
    A receipt failure is a technical FAIL even if a tab was hidden.
    A visible slow renderer is a FAIL, not eligible for an environment retry.
    """
    if not receipt_gates or not all(receipt_gates.values()):
        return 'FAIL'
    if hidden:
        return 'INVALID'
    return 'PASS' if draw_gates and all(draw_gates.values()) else 'FAIL'


def retry_allowed(status, attempt):
    return status == 'INVALID' and 1 <= attempt < MAX_ATTEMPTS


def exact_page(tabs, url):
    pages = [t for t in tabs if t.get('type') == 'page' and t.get('url') == url]
    if len(pages) > 1:
        raise ValueError('ambiguous Command Center CDP target')
    return pages[0] if pages else None
