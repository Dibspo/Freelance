"""Stable deduplication by project ID."""

from collections.abc import Iterable

from .models import Project


def deduplicate(projects: Iterable[Project]) -> tuple[list[Project], int]:
    """Keep the first occurrence of each ID within this batch."""
    unique: dict[int, Project] = {}
    duplicates = 0
    for project in projects:
        if project.id in unique:
            duplicates += 1
        else:
            unique[project.id] = project
    return list(unique.values()), duplicates
