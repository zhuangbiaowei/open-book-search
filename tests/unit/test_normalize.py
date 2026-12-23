from obs_core.models import Format
from obs_core.normalize import (
    author_similarity,
    fingerprint,
    isbn10_to_13,
    normalize_author,
    normalize_doi,
    normalize_format,
    normalize_isbn,
    normalize_language,
    normalize_text,
    normalize_title,
    parse_year,
    title_similarity,
    tokenize,
)
from obs_core.zh import chinese_variants, to_simplified, to_traditional


def test_isbn13_and_isbn10_conversion() -> None:
    isbn10, isbn13 = normalize_isbn("0-14-143951-3")
    assert isbn10 == "0141439513"
    assert isbn13 == "9780141439518"
    assert isbn10_to_13("0141439513") == "9780141439518"


def test_invalid_isbn_rejected() -> None:
    assert normalize_isbn("0141439510") == (None, None)
    assert normalize_isbn("9780141439519") == (None, None)
    assert normalize_isbn("not-an-isbn") == (None, None)


def test_normalize_language() -> None:
    assert normalize_language("eng") == "en"
    assert normalize_language("en-US") == "en"
    assert normalize_language("中文") == "zh"
    assert normalize_language("fre") == "fr"
    assert normalize_language("") is None
    assert normalize_language("klingon") is None
    assert normalize_language("123") is None


def test_normalize_author_and_title() -> None:
    assert normalize_author("Austen, Jane (1775-1817)") == "jane austen"
    assert normalize_author("Jane Austen") == "jane austen"
    assert normalize_title("The Great Gatsby") == "great gatsby"
    assert normalize_title("Pride & Prejudice") == "pride prejudice"


def test_cjk_tokenization_contains_bigrams() -> None:
    tokens = tokenize("史记菁华录")
    assert "史记菁华录" in tokens
    assert "史记" in tokens
    assert "记菁" in tokens


def test_title_and_author_similarity() -> None:
    assert title_similarity("The Great Gatsby", "great gatsby") == 1.0
    assert title_similarity("Moby-Dick", "Moby-Dick; or, The Whale") > 0.9
    assert title_similarity("The Odyssey", "The Iliad") < 0.5
    assert author_similarity(["Austen, Jane"], ["Jane Austen"]) == 1.0
    assert author_similarity(["Wells, H. G."], ["H. G. Wells"]) == 1.0
    assert author_similarity(["Jane Austen"], ["Emily Brontë"]) == 0.0


def test_doi_year_format() -> None:
    assert normalize_doi("https://doi.org/10.1234/ABC.Def") == "10.1234/abc.def"
    assert normalize_doi("doi: 10.1234/xyz") == "10.1234/xyz"
    assert normalize_doi("not a doi") is None
    assert parse_year("c2003") == 2003
    assert parse_year("1999-05-01") == 1999
    assert parse_year("99") is None
    assert normalize_format("application/epub+zip") is Format.EPUB
    assert normalize_format("Text PDF") is Format.PDF
    assert normalize_format("text/plain; charset=utf-8") is Format.TXT
    assert normalize_format("application/x-mobipocket-ebook") is Format.MOBI


def test_fingerprint() -> None:
    assert fingerprint("The Great Gatsby", ["Fitzgerald, F. Scott"]).startswith("great gatsby|")
    assert fingerprint("The Great Gatsby", ["Fitzgerald, F. Scott"]) == fingerprint(
        "Great Gatsby", ["F. Scott Fitzgerald"]
    )


def test_simplified_traditional_normalization_and_variants() -> None:
    assert to_simplified("國史大綱") == "国史大纲"
    assert to_traditional("国史大纲") == "國史大綱"
    assert chinese_variants("国史大纲") == ["国史大纲", "國史大綱"]
    assert chinese_variants("Pride and Prejudice") == ["Pride and Prejudice"]
    assert chinese_variants(None) == []
    assert normalize_title("國史大綱") == normalize_title("国史大纲") == "国史大纲"
    assert normalize_author("錢穆") == "钱穆"
    assert title_similarity("国史大纲", "國史大綱") == 1.0


def test_japanese_kana_marks_preserved_but_latin_accents_stripped() -> None:
    # 日文浊音/半浊音保留：ペスト(plague) ≠ ベスト(best)
    assert normalize_text("ペスト") != normalize_text("ベスト")
    assert normalize_text("ペスト") == "ペスト"
    assert title_similarity("ペスト", "ベスト・ノンフィクション") < 0.5
    # 拉丁变音符号仍被剥离
    assert normalize_text("Café") == "cafe"
    assert normalize_text("Misérables") == "miserables"
    assert normalize_text("Война и мир") == "война и мир"
