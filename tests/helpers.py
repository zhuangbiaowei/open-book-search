"""测试夹具加载辅助。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def fixture_text(name: str) -> str:
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


def fixture_json(name: str) -> Any:
    return json.loads(fixture_text(name))


def build_swarmholler_catalog(directory: Path) -> Path:
    """在 directory 下创建一套最小可用的 Swarmholler SQLite 索引（schema 与 swarmholler 一致）。"""
    import sqlite3

    directory.mkdir(parents=True, exist_ok=True)

    # swarmholler.db：books + FTS words（Z-Library 快照 + Gutenberg source_id<0）
    con = sqlite3.connect(directory / "swarmholler.db")
    con.executescript(
        """
        create table books(id integer primary key, title text, author text, year text,
                           lang text, format text, md5 blob, source_id integer);
        create virtual table words using fts5(title, author, content='books',
            content_rowid='id', tokenize='unicode61 remove_diacritics 2',
            detail=column, columnsize=0);
        """
    )
    con.executemany(
        "insert into books(title, author, year, lang, format, md5, source_id) values(?,?,?,?,?,?,?)",
        [
            ("Pride and Prejudice", "Austen, Jane", "", "en", "epub", None, 101),
            ("Pride and Prejudice", "Austen, Jane", "", "en", "", None, -1342),
            ("红楼梦", "曹雪芹", "1791", "zh", "pdf", None, 202),
        ],
    )
    con.execute("insert into words(words) values('rebuild')")
    con.commit()
    con.close()

    # libgen.db：books + FTS terms
    con = sqlite3.connect(directory / "libgen.db")
    con.executescript(
        """
        create table books(family text, id integer, md5 blob, title text, author text,
                           year text, lang text, extension text);
        create virtual table terms using fts5(title, author, content='books',
            tokenize='unicode61 remove_diacritics 2', detail=column, columnsize=0);
        """
    )
    con.executemany(
        "insert into books values(?,?,?,?,?,?,?,?)",
        [
            ("fiction", 1, None, "Dune", "Herbert, Frank", "1965", "en", "epub"),
            ("nonfiction", 2, None, "The Art of War", "Sunzi", "", "en", "pdf"),
        ],
    )
    con.execute("insert into terms(terms) values('rebuild')")
    con.commit()
    con.close()

    # zlib3.db：books + FTS terms（含 isbns JSON）
    con = sqlite3.connect(directory / "zlib3.db")
    con.executescript(
        """
        create table books(zlibrary_id integer, aacid text, title text, author text,
                           year text, lang text, format text, md5_reported text,
                           filesize_reported integer, isbns text, date_added text);
        create virtual table terms using fts5(title, author, content='books',
            tokenize='unicode61 remove_diacritics 2', detail=column, columnsize=0);
        """
    )
    con.execute(
        "insert into books values(?,?,?,?,?,?,?,?,?,?,?)",
        (
            555,
            "aacid-1",
            "Sapiens",
            "Harari, Yuval Noah",
            "2011",
            "en",
            "epub",
            None,
            None,
            json.dumps(["9780141439518"]),
            None,
        ),
    )
    con.execute("insert into terms(terms) values('rebuild')")
    con.commit()
    con.close()

    # arxiv.db：papers + FTS terms（开放获取）
    con = sqlite3.connect(directory / "arxiv.db")
    con.executescript(
        """
        create table papers(id text not null, title text, author text, year integer);
        create virtual table terms using fts5(title, author, content='papers',
            tokenize='unicode61 remove_diacritics 2', detail=column, columnsize=0);
        """
    )
    con.execute(
        "insert into papers values(?,?,?,?)",
        ("2101.00001", "Attention Is All You Need", "Vaswani, Ashish; Shazeer, Noam", 2017),
    )
    con.execute("insert into terms(terms) values('rebuild')")
    con.commit()
    con.close()

    # papers.db：IACR ePrint（开放获取）
    con = sqlite3.connect(directory / "papers.db")
    con.executescript(
        """
        create table papers(key text primary key, title text, author text, rights text, relative text);
        create table config(root text);
        create virtual table words using fts5(title, author, content='papers',
            tokenize='unicode61 remove_diacritics 2');
        """
    )
    con.execute(
        "insert into papers values(?,?,?,?,?)",
        ("2024/123", "On the Security of Something", "Doe, Jane", "CC BY", "2024/123.pdf"),
    )
    con.execute("insert into words(words) values('rebuild')")
    con.commit()
    con.close()

    # native_aa.db：items + dois + FTS terms
    con = sqlite3.connect(directory / "native_aa.db")
    con.executescript(
        """
        create table shards(sha256 text primary key, name text, records integer);
        create table items(rid blob unique not null, title text, author text, year text,
                           lang text, format text, content_type text, filesize integer,
                           paths text, doi text, scimag_id integer);
        create table dois(doi text collate nocase, item integer, primary key(doi, item)) without rowid;
        create virtual table terms using fts5(title, author, content='items',
            tokenize='unicode61 remove_diacritics 2', detail=column, columnsize=0);
        """
    )
    con.execute(
        "insert into items(rid, title, author, year, lang, format, doi) values(?,?,?,?,?,?,?)",
        (b"\x01\x02", "A Native Metadata Monograph", "Doe, Jane", "2020", "en", "pdf", "10.1234/native.1"),
    )
    con.execute("insert into terms(terms) values('rebuild')")
    con.execute("insert into dois values(?, ?)", ("10.1234/native.1", 1))
    con.commit()
    con.close()

    return directory
