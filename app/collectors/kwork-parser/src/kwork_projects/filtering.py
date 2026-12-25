"""Unicode-aware exact token/phrase matching, without stemming."""

import re
import unicodedata

from .config import Settings
from .models import Project


def normalize(text: str) -> str:
    """Casefold and normalize punctuation/spacing; preserve + and # in tech names."""
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(re.findall(r"[^\W_]+(?:[+#]+)?", text))


class KeywordFilter:
    """Compile once, then apply to many projects. Empty keywords match all."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.keywords: dict[str, str] = {}
        for keyword in settings.keywords:
            normalized = normalize(keyword)
            if not normalized:
                raise ValueError("Keyword must contain letters or digits")
            self.keywords.setdefault(normalized, keyword)

    def apply(self, project: Project) -> Project | None:
        """Return a copy with matches, or None when the mode is unsatisfied."""
        texts = [f" {normalize(getattr(project, f))} " for f in self.settings.fields]
        matched = tuple(
            original for normalized, original in self.keywords.items()
            if any(f" {normalized} " in text for text in texts)
        )
        accepted = not self.keywords or (
            len(matched) == len(self.keywords)
            if self.settings.mode == "AND" else bool(matched)
        )
        return project.model_copy(update={"matched_keywords": matched}) if accepted else None
