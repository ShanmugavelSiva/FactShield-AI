"""Historical production text cleaner from Git commit 14a20d5.

Do not alter this function without retraining the production model or adding a
separate versioned preprocessing contract.
"""

import re


def clean_text(text: object) -> str:
    """Reproduce the original production cleaner exactly."""
    text = str(text).lower()
    text = re.sub(r"http\S+|www\S+|https\S+", " ", text)
    text = re.sub(r"[^a-zA-Z\s]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text
