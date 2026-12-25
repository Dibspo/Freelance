"""Public integration API for Freelance Monitor."""

from .config import Settings, load_cookie
from .deduplication import deduplicate
from .filtering import KeywordFilter, normalize
from .models import ParseResult, Project, RunResult
from .parser import ParseError, parse_projects
from .service import collect, process_html
from .transport import KworkClient, RetrievalError

__all__ = [
    "Settings", "load_cookie", "Project", "ParseResult", "RunResult",
    "ParseError", "parse_projects", "KeywordFilter", "normalize", "deduplicate",
    "KworkClient", "RetrievalError", "collect", "process_html",
]
