from __future__ import annotations

from pathlib import Path

from obs_core.aliases import AliasTable, load_alias_table
from obs_core.models import AdapterRecord, CandidateAccess, Query, WorkCandidate
from obs_core.normalize import author_similarity
from obs_core.planner import QueryPlanner
from obs_core.rank import Ranker
from obs_core.resolver import DecisionType, WorkRef, decide
from obs_core.zh import (
    pinyin_similarity,
    to_pinyin,
    to_pinyin_compact,
    to_pinyin_initials,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _candidate(work_id: str, title: str, authors: list[str], **kwargs) -> WorkCandidate:
    base = {
        "work_id": work_id,
        "title": title,
        "authors": authors,
        "languages": ["zh"],
        "identifiers": set(),
        "editions": [],
        "access_points": [
            CandidateAccess(
                access_type=__import__("obs_core.models", fromlist=["AccessType"]).AccessType.FREE_DOWNLOAD,
                source_id="gutenberg",
                url="https://www.gutenberg.org/ebooks/1",
            )
        ],
        "source_ids": ["gutenberg"],
    }
    base.update(kwargs)
    return WorkCandidate(**base)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 拼音
# ---------------------------------------------------------------------------


def test_pinyin_conversion() -> None:
    assert to_pinyin("國史大綱") == "guo shi da gang"
    assert to_pinyin("国史大纲") == "guo shi da gang"
    assert to_pinyin_compact("國史大綱") == "guoshidagang"
    assert to_pinyin_initials("國史大綱") == "gsdg"
    assert to_pinyin_initials("红楼梦") == "hlm"
    assert to_pinyin("Mu Qian") == "mu qian"
    assert to_pinyin_compact("On Liberty") == "onliberty"


def test_pinyin_similarity() -> None:
    assert pinyin_similarity("guo shi da gang", "國史大綱") == 1.0
    assert pinyin_similarity("guoshidagang", "國史大綱") == 1.0
    assert pinyin_similarity("gsdg", "國史大綱") == 0.95
    assert pinyin_similarity("guoshi", "國史大綱") == 0.85
    assert pinyin_similarity("guo shi da gang", "红楼梦") == 0.0
    assert pinyin_similarity("国史", "國史大綱") == 0.0  # 查询含 CJK，由文本匹配处理
    assert pinyin_similarity("pride", "Pride and Prejudice") == 0.0


def test_author_pinyin_matching_handles_name_order() -> None:
    assert author_similarity(["Mu Qian"], ["錢穆"]) == 1.0
    assert author_similarity(["Qian Mu"], ["钱穆"]) == 1.0
    assert author_similarity(["Mu Qian"], ["鲁迅"]) == 0.0


# ---------------------------------------------------------------------------
# 别名表
# ---------------------------------------------------------------------------


def test_alias_table_expand_and_same_group() -> None:
    table = load_alias_table(REPO_ROOT / "config/aliases.yaml")
    variants = table.expand_title("论自由")
    assert "论自由" in variants and "On Liberty" in variants
    assert table.same_title("论自由", "On Liberty") is True
    assert table.same_title("论自由", "红楼梦") is False
    author_variants = table.expand_author("孙武")
    assert "Sun Tzu" in author_variants
    assert table.same_author("Sun Tzu", "孙武") is True
    assert table.same_author("孙武", "柏拉图") is False


def test_author_similarity_uses_alias_table() -> None:
    table = load_alias_table(REPO_ROOT / "config/aliases.yaml")
    assert author_similarity(["Sun Tzu"], ["孙武"]) < 1.0
    assert author_similarity(["Sun Tzu"], ["孙武"], table) == 1.0
    assert author_similarity(["柏拉图"], ["Plato"], table) == 1.0


def test_planner_expands_title_variants_via_alias_table() -> None:
    table = AliasTable.from_dict(
        {"titles": [{"canonical": "On Liberty", "aliases": ["论自由", "群己权界论"]}]}
    )
    planner = QueryPlanner(table)
    parsed = planner.parse(Query(text="论自由"))
    assert parsed.title_variants == ["论自由", "On Liberty", "群己权界论"]
    assert parsed.title_variants[0] == "论自由"
    # 无别名表时仅保留原文
    parsed_plain = QueryPlanner().parse(Query(text="论自由"))
    assert parsed_plain.title_variants == ["论自由"]


def test_ranker_alias_and_pinyin_gate() -> None:
    table = AliasTable.from_dict(
        {
            "titles": [{"canonical": "On Liberty", "aliases": ["论自由"]}],
            "authors": [{"canonical": "John Stuart Mill", "aliases": ["约翰·穆勒"]}],
        }
    )
    planner = QueryPlanner(table)
    ranker = Ranker(alias_table=table)
    target = _candidate("w1", "On Liberty", ["john stuart mill"])
    unrelated = _candidate("w2", "红楼梦", ["曹雪芹"])

    parsed = planner.parse(Query(text="论自由"))
    assert ranker.matches_query(target, parsed) is True
    assert ranker.matches_query(unrelated, parsed) is False
    ranked = ranker.rank([unrelated, target], parsed)
    assert [item.candidate.work_id for item in ranked] == ["w1"]

    pinyin_parsed = planner.parse(Query(text="guo shi da gang"))
    chinese_book = _candidate("w3", "國史大綱", ["钱穆"])
    assert ranker.matches_query(chinese_book, pinyin_parsed) is True
    assert ranker.matches_query(unrelated, pinyin_parsed) is False

    initial_parsed = planner.parse(Query(text="hlm"))
    assert ranker.matches_query(unrelated, initial_parsed) is True


def test_resolver_merges_translated_titles_via_alias_table() -> None:
    table = AliasTable.from_dict(
        {
            "titles": [{"canonical": "On Liberty", "aliases": ["论自由"]}],
            "authors": [{"canonical": "John Stuart Mill", "aliases": ["约翰·穆勒"]}],
        }
    )
    record = AdapterRecord(
        source_id="openlibrary",
        source_record_id="r1",
        title="论自由",
        authors=["约翰·穆勒"],
        language="zh",
        published_year=2020,
    )
    work = WorkRef(
        work_id="w1",
        title="On Liberty",
        authors=["John Stuart Mill"],
        language="en",
        year=1859,
    )
    decision = decide(record, [work], alias_table=table)
    assert decision.type is DecisionType.AUTO_MERGE
    assert decision.work_id == "w1"
    # 无别名表时无法归并
    assert decide(record, [work]).type is DecisionType.CREATE_NEW


def test_bible_alias_expands_multilingual_variants() -> None:
    table = load_alias_table(REPO_ROOT / "config/aliases.yaml")
    variants = set(table.expand_title("Bible"))
    assert {"Bible", "Biblia", "Bibel", "圣经", "聖書", "Библия"} <= variants
    assert table.same_title("Bible", "聖經") is True
    assert table.same_title("Biblia", "聖書") is True
    assert table.same_title("Bible", "Pride and Prejudice") is False

    planner = QueryPlanner(table)
    parsed = planner.parse(Query(text="Bible"))
    assert parsed.lang_hint == "en"
    assert "Biblia" in parsed.title_variants and "聖書" in parsed.title_variants
    adapter_query = parsed.to_adapter_query()
    assert "Biblia" in adapter_query.alternatives
    assert "聖書" in adapter_query.alternatives
    assert "Bible" not in adapter_query.alternatives


def test_the_plague_and_camus_alias_expansion() -> None:
    table = load_alias_table(REPO_ROOT / "config/aliases.yaml")
    assert {"The Plague", "La Peste", "鼠疫", "ペスト", "Die Pest", "Чума"} <= set(table.expand_title("鼠疫"))
    assert table.same_title("鼠疫", "La Peste") is True
    assert table.same_title("鼠疫", "The Plague") is True
    assert table.same_author("加缪", "Albert Camus") is True
    assert table.same_author("加缪", "Camus") is True

    planner = QueryPlanner(table)
    parsed = planner.parse(Query(text="鼠疫"))
    assert parsed.lang_hint == "zh"
    assert "La Peste" in parsed.title_variants and "The Plague" in parsed.title_variants
    adapter_query = parsed.to_adapter_query()
    assert "La Peste" in adapter_query.alternatives
    assert "The Plague" in adapter_query.alternatives


def test_multi_token_query_expands_each_token_and_author_query_carries_variants() -> None:
    table = load_alias_table(REPO_ROOT / "config/aliases.yaml")
    planner = QueryPlanner(table)

    mixed = planner.parse(Query(text="加缪 鼠疫"))
    assert "La Peste" in mixed.title_variants
    assert "The Plague" in mixed.title_variants
    mixed_query = mixed.to_adapter_query()
    assert "La Peste" in mixed_query.alternatives
    assert "The Plague" in mixed_query.alternatives

    author_parsed = planner.parse(Query(author="加缪"))
    assert "Albert Camus" in author_parsed.author_variants
    assert "Camus" in author_parsed.author_variants
    author_query = author_parsed.to_adapter_query()
    assert author_query.alternatives[0] in {"Albert Camus", "Camus", "卡缪", "カミュ", "加繆"}
    assert "Albert Camus" in author_query.alternatives

    # 普通英文标题查询不应把冠词等无关词加入变体
    plain = planner.parse(Query(text="The Plague"))
    assert "The" not in plain.to_adapter_query().alternatives


def test_brief_history_of_time_alias_and_author() -> None:
    table = load_alias_table(REPO_ROOT / "config/aliases.yaml")
    variants = set(table.expand_title("时间简史"))
    assert {"时间简史", "A Brief History of Time", "Une brève histoire du temps"} <= variants
    assert "時間簡史" not in variants  # 归一去重：简繁同形只保留一个
    assert {"霍金", "Stephen Hawking", "Hawking"} <= set(table.expand_author("霍金"))
    planner = QueryPlanner(table)
    parsed = planner.parse(Query(text="时间简史"))
    assert parsed.lang_hint == "zh"
    assert "A Brief History of Time" in parsed.title_variants
    mixed = planner.parse(Query(text="霍金 时间简史"))
    assert "A Brief History of Time" in mixed.title_variants
    author_parsed = planner.parse(Query(author="霍金"))
    assert "Stephen Hawking" in author_parsed.author_variants


def test_reverse_pinyin_matches_romanized_chinese_titles() -> None:
    # 中文查询 ↔ 拉丁转写的中文书名（Open Library 常见）
    assert pinyin_similarity("福尔摩斯", "Fu er mo si tan an ji") >= 0.85
    assert pinyin_similarity("福尔摩斯", "Da zhen tan Fu'ermosi") >= 0.85
    assert pinyin_similarity("福尔摩斯", "Pride and Prejudice") == 0.0
    assert pinyin_similarity("鼠疫", "Some Latin Title") == 0.0
    # 原有正向拼音方向不受影响
    assert pinyin_similarity("guo shi da gang", "國史大綱") == 1.0
    assert pinyin_similarity("国史", "國史大綱") == 0.0


def test_giants_my_name_is_red_and_sherlock_aliases() -> None:
    table = load_alias_table(REPO_ROOT / "config/aliases.yaml")
    assert {"巨人的陨落", "Fall of Giants"} <= set(table.expand_title("巨人的陨落"))
    assert {"我的名字叫红", "My Name Is Red", "Benim Adım Kırmızı"} <= set(table.expand_title("我的名字叫红"))
    assert {"福尔摩斯", "Sherlock Holmes", "The Adventures of Sherlock Holmes"} <= set(
        table.expand_title("福尔摩斯")
    )
    assert {"肯·福莱特", "Ken Follett"} <= set(table.expand_author("肯·福莱特"))
    assert {"奥尔罕·帕慕克", "Orhan Pamuk"} <= set(table.expand_author("奥尔罕·帕慕克"))
    assert {"柯南·道尔", "Arthur Conan Doyle", "Conan Doyle"} <= set(table.expand_author("柯南·道尔"))


def test_related_titles_expand_for_recall_but_never_merge_series_works() -> None:
    table = load_alias_table(REPO_ROOT / "config/aliases.yaml")

    # 搜索召回：搜「福尔摩斯」仍能召回系列各集
    variants = set(table.expand_title("福尔摩斯"))
    assert {"The Adventures of Sherlock Holmes", "The Return of Sherlock Holmes"} <= variants
    planner = QueryPlanner(table)
    parsed = planner.parse(Query(text="福尔摩斯"))
    assert {"The Adventures of Sherlock Holmes", "The Return of Sherlock Holmes"} <= set(
        parsed.title_variants
    )

    # 身份判定：同系列的不同短篇集不是同一作品
    assert table.same_title("The Adventures of Sherlock Holmes", "The Return of Sherlock Holmes") is False
    identity_variants = set(table.expand_title_identity("The Adventures of Sherlock Holmes"))
    assert "The Return of Sherlock Holmes" not in identity_variants

    # 回归：缺少年份和出版社时，两集不能被自动合并（此前会得到 0.90 auto_merge）
    record = AdapterRecord(
        source_id="openlibrary",
        source_record_id="OL_ADVENTURES",
        title="The Adventures of Sherlock Holmes",
        authors=["Arthur Conan Doyle"],
        language="en",
    )
    work = WorkRef(
        work_id="w_return",
        title="The Return of Sherlock Holmes",
        authors=["Arthur Conan Doyle"],
        language="en",
    )
    decision = decide(record, [work], alias_table=table)
    assert decision.type is not DecisionType.AUTO_MERGE
    assert not decision.should_merge
    assert decision.score < 0.86
