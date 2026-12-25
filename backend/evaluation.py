"""Small labeled regression set for the rule-based recommendation engine."""

EXAMPLES = (
    ("Call me tomorrow", "Call"),
    ("Can we tour the flat?", "Site Visit"),
    ("What is the asking price?", "General"),
    ("I want to negotiate", "Escalation"),
    ("Please do not call me", "General"),
    ("Call karein after 6", "Call"),
    ("Ghar dekhna hai", "Site Visit"),
    ("Qeemat 3 crore hai?", "General"),
    ("Manager se baat karni hai", "Escalation"),
    ("Call mat karna", "General"),
    ("مجھے کال کریں", "Call"),
    ("گھر دیکھنا ہے", "Site Visit"),
    ("قیمت ۸۰ لاکھ ہے؟", "General"),
    ("مجھے شکایت ہے", "Escalation"),
    ("کال نہ کریں", "General"),
)


def evaluate(recommend):
    failures = []
    for message, expected in EXAMPLES:
        _, actual, _ = recommend(message)
        if actual != expected:
            failures.append(dict(message=message, expected=expected, actual=actual))
    total = len(EXAMPLES)
    return dict(total=total, correct=total - len(failures), failures=failures,
                accuracy=round(100 * (total - len(failures)) / total, 1))


if __name__ == "__main__":
    from .work_queue import recommend
    print(evaluate(recommend))
