"""Pure parsing of the observed Kwork HTML state; never execute scripts."""

import json
import re
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from html import unescape
from typing import Any

from pydantic import ValidationError
from selectolax.lexbor import LexborHTMLParser

from .models import ParseResult, Project


class ParseError(ValueError):
    """HTML is not a recognized marketplace response."""


def plain_text(value: Any) -> str:
    """Extract visible text and decode entities from a source field."""
    if not isinstance(value, str):
        return ""
    tree = LexborHTMLParser(value)
    for node in tree.css("script, style"):
        node.decompose()
    return " ".join(unescape(tree.text(separator=" ")).split())


def parse_projects(html: str, *, retrieved_at: datetime | None = None) -> ParseResult:
    """Parse window.stateData.wants; skip invalid rows and count errors.

    Missing state is an error, whereas an explicit empty wants array is valid.
    One shared UTC retrieval timestamp is assigned to all parsed rows.
    """
    tree = LexborHTMLParser(html)
    state = None
    for script in tree.css("script"):
        text = script.text()
        match = re.search(r"\bwindow\.stateData\s*=\s*", text)
        if match:
            try:
                state, _ = json.JSONDecoder().raw_decode(text[match.end():])
            except (ValueError, RecursionError) as exc:
                raise ParseError("Malformed marketplace state") from exc
            break
    if not isinstance(state, dict) or not isinstance(state.get("wants"), list):
        raise ParseError("Marketplace state missing or changed; login/challenge possible")
    errors: Counter[str] = Counter()
    projects = []
    timestamp = retrieved_at or datetime.now(UTC)
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("retrieved_at must be timezone aware")

    def number(value: Any, field: str, *, integer: bool = False,
               maximum: int | None = None) -> Decimal | int | None:
        if value is None or value == "":
            return None
        try:
            if isinstance(value, bool):
                raise ValueError
            result = Decimal(str(value))
            if not result.is_finite() or result < 0:
                raise ValueError
            if maximum is not None and result > maximum:
                raise ValueError
            if integer and result != result.to_integral_value():
                raise ValueError
            return int(result) if integer else result
        except (ValueError, InvalidOperation):
            errors[f"invalid_{field}"] += 1
            return None

    for row in state["wants"]:
        if not isinstance(row, dict):
            errors["invalid_project"] += 1
            continue
        user = row.get("user")
        data = user.get("data") if isinstance(user, dict) else None
        data = data if isinstance(data, dict) else {}
        try:
            raw_id = row.get("id")
            if isinstance(raw_id, bool) or not re.fullmatch(r"[1-9][0-9]*", str(raw_id)):
                raise ValueError
            project = Project(
                id=int(raw_id), title=plain_text(row.get("name")),
                description=plain_text(row.get("description")),
                url=f"https://kwork.ru/projects/{raw_id}/view",
                desired_budget=number(row.get("priceLimit"), "desired_budget"),
                maximum_budget=number(row.get("possiblePriceLimit"), "maximum_budget"),
                proposals=number(row.get("kwork_count"), "proposals", integer=True),
                remaining_time=plain_text(row.get("timeLeft")) or None,
                client_hiring_rate=number(
                    data.get("wants_hired_percent"), "hiring_rate", maximum=100
                ),
                retrieved_at=timestamp,
            )
            projects.append(project)
        except (ValueError, ValidationError):
            errors["invalid_project"] += 1
    return ParseResult(projects=projects, processed=len(state["wants"]), errors=dict(errors))
