import re


def assess_booking_priority(issue_description: str) -> tuple[str, str]:
    normalized = issue_description.casefold()
    critical_terms = (
        r"\b(smoke|fire|brake failure|steering failure|unsafe|stranded)\b",
    )
    urgent_terms = (
        r"\b(breakdown|won't start|not starting|overheating|warning light|urgent)\b",
    )
    flexible_terms = (r"\b(flexible|any time|no rush)\b",)
    if any(re.search(term, normalized) for term in critical_terms):
        return "CRITICAL", "Customer wording matched a configured critical-priority rule."
    if any(re.search(term, normalized) for term in urgent_terms):
        return "URGENT", "Customer wording matched a configured urgent-priority rule."
    if any(re.search(term, normalized) for term in flexible_terms):
        return "FLEXIBLE", "Customer indicated scheduling flexibility."
    return "NORMAL", "No configured urgency rule matched the customer wording."
