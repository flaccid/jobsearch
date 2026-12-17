import html
import re

from bs4 import BeautifulSoup


def readable_text(value):
    """Preserve paragraph and list boundaries without rendering source HTML."""
    value = value or ""
    if re.search(r"&lt;/?(?:p|div|ul|li|br|h[1-6])\b", value, re.I):
        value = html.unescape(value)
    if re.search(r"</?[a-z][\w:-]*(?:\s[^>]*|/?)>", value, re.I):
        soup = BeautifulSoup(value, "html.parser")
        for tag in soup(["style", "script"]):
            tag.decompose()
        for text in soup.find_all(string=True):
            text.replace_with(re.sub(r"\s+", " ", text))
        for tag in soup.find_all(["p", "div", "section", "li", "br", "h1", "h2", "h3", "h4", "h5", "h6"]):
            separator = "\n" if tag.name in {"br", "li"} else "\n\n"
            tag.insert_before(separator + ("• " if tag.name == "li" else ""))
            tag.insert_after(separator)
        value = soup.get_text()
    lines = []
    for line in value.splitlines():
        line = " ".join(line.split())
        # Older plain-text imports lost all their block boundaries.
        if len(line) > 900:
            line = re.sub(r"(?<=[.!?])\s+(?=[A-Z])", "\n\n", line)
        lines.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
