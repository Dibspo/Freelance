from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest

from app.models import Source
from app.processing import (
    ProcessingConfig,
    content_digest,
    normalize_advertisement,
    process_advertisements,
)


SOURCE = Source(platform="example", name="primary")
NOW = datetime(2026, 12, 24, 12, tzinfo=UTC)


def record(**overrides):
    value = {
        "external_id": "job-1",
        "title": "  Python   Engineer ",
        "description": " Build\nAPIs  ",
        "original_url": " https://example.test/job-1 ",
        "published_at": NOW - timedelta(days=1),
    }
    value.update(overrides)
    return value


async def records(*values) -> AsyncIterator[dict]:
    for value in values:
        yield value


class MemoryRepository:
    def __init__(self, hashes=()):
        self.hashes = set(hashes)
        self.checked = []

    async def contains_content_hash(self, content_hash: str) -> bool:
        self.checked.append(content_hash)
        return content_hash in self.hashes


def test_normalization_collapses_whitespace_and_sets_source():
    advertisement = normalize_advertisement(record(), SOURCE, collected_at=NOW)
    assert advertisement.title == "Python Engineer"
    assert advertisement.description == "Build APIs"
    assert advertisement.original_url == "https://example.test/job-1"
    assert advertisement.source_platform == SOURCE.platform
    assert advertisement.collected_at == NOW
    assert len(advertisement.content_hash) == 64


def test_digest_is_stable_across_case_whitespace_and_sources():
    left = normalize_advertisement(record(), SOURCE)
    right = normalize_advertisement(
        record(
            external_id="elsewhere-99",
            title="python engineer",
            description="Build APIs",
            original_url="https://other.test/99",
        ),
        Source(platform="other", name="secondary"),
    )
    assert left.content_hash == right.content_hash
    assert content_digest("Python  Engineer", "Build\nAPIs") == left.content_hash


@pytest.mark.asyncio
async def test_age_and_budget_rejections_skip_keyword_analysis(monkeypatch):
    def unexpected_analysis(*args):
        pytest.fail("Rejected records should skip keyword analysis")

    monkeypatch.setattr("app.processing.filter._matches_keywords", unexpected_analysis)
    config = ProcessingConfig(include_keywords=("бот",), minimum_budget=500, max_age_days=2)
    inputs = records(
        record(budget=100),
        record(budget=500, published_at=NOW - timedelta(days=3)),
    )
    assert not [ad async for ad in process_advertisements(inputs, SOURCE, config, now=NOW)]


@pytest.mark.asyncio
async def test_keyword_include_and_exclusion_filters():
    config = ProcessingConfig(include_keywords=("python",), exclude_keywords=("senior",))
    output = [
        item
        async for item in process_advertisements(
            records(record(), record(title="Senior Python Engineer"), record(title="Designer")),
            SOURCE,
            config,
            now=NOW,
        )
    ]
    assert len(output) == 1
    assert output[0].title == "Python Engineer"


@pytest.mark.asyncio
@pytest.mark.parametrize(("include", "exclude", "title", "description", "expected"), [
    (("java",), (), "JavaScript", "", False),
    (("бот",), (), "Заработок", "", False),
    (("бот",), (), "Нужны ботинки", "", False),
    (("бот",), (), "Разработка БОТА", "", True),
    (("бот",), (), "Создать Telegram-ботов", "", True),
    (("бот",), (), "Боты", "", True),
    (("бот",), (), "бот2", "", False),
    (("парсер",), (), "Задача", "Создание парсеров", True),
    (("разработка бота",), (), "Занимаемся разработкой  ботов", "", True),
    (("разработка бота",), (), "Разработка сайта для бота", "", False),
    (("разработка бота",), (), "Разработка", "бота", False),
    (("web  developer",), (), "Задача", "WEB\nDeveloper", True),
    (("python", "бот"), (), "Проект", "Нужен PYTHON!", True),
    (("java", "бот"), (), "Проект", "Нужен бот", True),
    (("python",), ("spam",), "Python", "antispam", True),
    (("python",), ("бот",), "Python", "Для ботов", False),
    ((), ("парсер",), "Создание парсера", "", False),
    ((), (), "Любая задача", "", True),
    (("C++",), (), "Ищем C++ разработчика", "", True),
    (("C#",), (), "C#.", "", True),
    ((".NET",), (), "Нужен .NET", "", True),
    (("Node.js",), (), "NodeXjs", "", False),
    (("Node.js",), (), "Работа с NODE.JS", "", True),
])
async def test_keyword_boundaries_and_forms(include, exclude, title, description, expected):
    config = ProcessingConfig(include_keywords=include, exclude_keywords=exclude)
    data = records(record(title=title, description=description))
    accepted = [item async for item in process_advertisements(data, SOURCE, config)]
    assert bool(accepted) == expected


@pytest.mark.asyncio
async def test_publication_cutoff_excludes_old_keeps_recent_and_missing_dates():
    config = ProcessingConfig(max_age_days=7)
    output = [
        item
        async for item in process_advertisements(
            records(
                record(external_id="old", description="Old", published_at=NOW - timedelta(days=8)),
                record(external_id="recent", description="Recent", published_at=NOW - timedelta(days=7)),
                record(external_id="unknown", description="Unknown", published_at=None),
            ),
            SOURCE,
            config,
            now=NOW,
        )
    ]
    assert [item.external_id for item in output] == ["recent", "unknown"]


@pytest.mark.asyncio
async def test_minimum_budget_excludes_missing_and_lower_budgets():
    output = [
        item
        async for item in process_advertisements(
            records(
                record(external_id="unknown", budget=None),
                record(external_id="low", budget="99.99"),
                record(external_id="meets", budget="100"),
            ),
            SOURCE,
            ProcessingConfig(minimum_budget=100),
            now=NOW,
        )
    ]
    assert [item.external_id for item in output] == ["meets"]


@pytest.mark.asyncio
async def test_duplicate_content_across_sources_and_persisted_reviewed_content_is_skipped():
    base = normalize_advertisement(record(), SOURCE).content_hash
    repository = MemoryRepository({base})
    output = [
        item
        async for item in process_advertisements(
            records(
                record(),
                record(external_id="same-source-copy"),
                record(external_id="from-other-source"),
            ),
            Source(platform="second", name="feed"),
            ProcessingConfig(),
            repository=repository,
            now=NOW,
        )
    ]
    assert output == []
    assert repository.checked == [base]


@pytest.mark.asyncio
async def test_in_batch_duplicates_are_yielded_once_and_malformed_records_skipped():
    output = [
        item
        async for item in process_advertisements(
            records(record(), record(external_id="duplicate"), {"title": "missing fields"}),
            SOURCE,
            ProcessingConfig(),
            now=NOW,
        )
    ]
    assert len(output) == 1
