"""生成评测题库种子集（>=200 道）：python -m obs_eval.generate_seed

题库构成（对应开发计划 §八）：
- title 40 / keyword 40 / author 30 / isbn 10 / year 30 / natural 30 / chinese 20
题库是回归资产：新增题目直接在 BOOKS 中追加并重新生成。
"""

from __future__ import annotations

import json
from pathlib import Path

# title, author, year, isbn13(可选), topic(自然语言描述)
WESTERN: list[dict] = [
    {"title": "Pride and Prejudice", "author": "Jane Austen", "year": 1813, "isbn13": "9780141439518",
     "topic": "a novel about courtship and marriage in Regency England"},
    {"title": "Sense and Sensibility", "author": "Jane Austen", "year": 1811,
     "topic": "two sisters and their contrasting temperaments in Regency England"},
    {"title": "Emma", "author": "Jane Austen", "year": 1815,
     "topic": "a well-meaning matchmaker who misreads the feelings of her friends"},
    {"title": "Moby-Dick", "author": "Herman Melville", "year": 1851, "isbn13": "9780142437247",
     "topic": "a whaling voyage driven by one captain's obsession with a white whale"},
    {"title": "The Adventures of Huckleberry Finn", "author": "Mark Twain", "year": 1884,
     "topic": "a boy and a runaway enslaved man travelling down the Mississippi River"},
    {"title": "The Adventures of Tom Sawyer", "author": "Mark Twain", "year": 1876,
     "topic": "a mischievous boy's adventures in a small town on the Mississippi"},
    {"title": "The Great Gatsby", "author": "F. Scott Fitzgerald", "year": 1925, "isbn13": "9780743273565",
     "topic": "wealth, longing and the American dream in the Jazz Age"},
    {"title": "Frankenstein", "author": "Mary Shelley", "year": 1818, "isbn13": "9780141439471",
     "topic": "a scientist who creates a living creature and is haunted by it"},
    {"title": "Dracula", "author": "Bram Stoker", "year": 1897,
     "topic": "a gothic horror novel about a vampire count who moves to England"},
    {"title": "The Picture of Dorian Gray", "author": "Oscar Wilde", "year": 1890, "isbn13": "9780141439570",
     "topic": "a portrait that ages while its subject stays young"},
    {"title": "The Odyssey", "author": "Homer", "year": None,
     "topic": "a long journey home after the Trojan War, full of monsters and detours"},
    {"title": "The Iliad", "author": "Homer", "year": None,
     "topic": "the final weeks of the Trojan War and the wrath of Achilles"},
    {"title": "The Republic", "author": "Plato", "year": None, "isbn13": "9780140455113",
     "topic": "a dialogue on justice and the ideal state"},
    {"title": "Meditations", "author": "Marcus Aurelius", "year": None, "isbn13": "9780140449334",
     "topic": "a Roman emperor's private notes on stoic philosophy"},
    {"title": "The Prince", "author": "Niccolò Machiavelli", "year": 1532,
     "topic": "a political treatise on how rulers acquire and keep power"},
    {"title": "The Art of War", "author": "Sun Tzu", "year": None, "isbn13": "9781599869773",
     "topic": "an ancient Chinese treatise on strategy and conflict"},
    {"title": "The Divine Comedy", "author": "Dante Alighieri", "year": None,
     "topic": "an allegorical journey through hell, purgatory and paradise"},
    {"title": "The Wealth of Nations", "author": "Adam Smith", "year": 1776,
     "topic": "the foundations of classical economics and the division of labour"},
    {"title": "On Liberty", "author": "John Stuart Mill", "year": 1859,
     "topic": "a political essay on individual freedom and the limits of state power"},
    {"title": "The Origin of Species", "author": "Charles Darwin", "year": 1859,
     "topic": "a scientific work on evolution by natural selection"},
    {"title": "The Communist Manifesto", "author": "Karl Marx", "year": 1848,
     "topic": "a political pamphlet about class struggle and history"},
    {"title": "Walden", "author": "Henry David Thoreau", "year": 1854,
     "topic": "two years of simple living alone by a pond in Massachusetts"},
    {"title": "The Souls of Black Folk", "author": "W. E. B. Du Bois", "year": 1903,
     "topic": "a collection of essays on race and African American life"},
    {"title": "The Jungle Book", "author": "Rudyard Kipling", "year": 1894,
     "topic": "stories of a boy raised by wolves in the Indian jungle"},
    {"title": "A Tale of Two Cities", "author": "Charles Dickens", "year": 1859,
     "topic": "a historical novel set in London and Paris during the French Revolution"},
    {"title": "Great Expectations", "author": "Charles Dickens", "year": 1861,
     "topic": "an orphan boy named Pip and his change of fortune in Victorian England"},
    {"title": "Jane Eyre", "author": "Charlotte Brontë", "year": 1847,
     "topic": "a governess in a lonely English manor and its mysterious master"},
    {"title": "Wuthering Heights", "author": "Emily Brontë", "year": 1847,
     "topic": "a stormy love story on the Yorkshire moors"},
    {"title": "The War of the Worlds", "author": "H. G. Wells", "year": 1898,
     "topic": "a Martian invasion of Victorian England"},
    {"title": "The Time Machine", "author": "H. G. Wells", "year": 1895,
     "topic": "an inventor travels to the far future and finds what became of humanity"},
    {"title": "The Metamorphosis", "author": "Franz Kafka", "year": 1915,
     "topic": "a travelling salesman wakes up transformed into a giant insect"},
    {"title": "Crime and Punishment", "author": "Fyodor Dostoevsky", "year": 1866,
     "topic": "a poor student in St Petersburg who commits a murder"},
    {"title": "War and Peace", "author": "Leo Tolstoy", "year": 1869,
     "topic": "Russian aristocratic families during the Napoleonic wars"},
    {"title": "Anna Karenina", "author": "Leo Tolstoy", "year": 1878,
     "topic": "a tragic love affair in Russian high society"},
    {"title": "Don Quixote", "author": "Miguel de Cervantes", "year": 1605,
     "topic": "a gentleman who reads too many chivalric romances and becomes a knight"},
    {"title": "Leviathan", "author": "Thomas Hobbes", "year": 1651,
     "topic": "a political treatise on the social contract and a strong sovereign state"},
    {"title": "Nicomachean Ethics", "author": "Aristotle", "year": None,
     "topic": "a philosophical work on happiness and virtue"},
    {"title": "The Aeneid", "author": "Virgil", "year": None,
     "topic": "an epic poem about the Trojan hero Aeneas and the founding of Rome"},
    {"title": "1984", "author": "George Orwell", "year": 1949, "isbn13": "9780451524935",
     "topic": "a totalitarian surveillance state and one man's rebellion"},
    {"title": "To Kill a Mockingbird", "author": "Harper Lee", "year": 1960, "isbn13": "9780061120084",
     "topic": "a lawyer defending a Black man in a segregated Southern town"},
]

CHINESE: list[dict] = [
    {"title": "史记菁华录", "zh_title": "史记", "zh_author": "司马迁", "aliases": ["史记菁华录"]},
    {"title": "道德经", "zh_title": "道德经", "zh_author": "老子",
     "aliases": ["Tao Te Ching", "Daodejing", "Dao De Jing", "道德經"]},
    {"title": "论语", "zh_title": "论语", "zh_author": "孔子", "aliases": ["The Analects"]},
    {"title": "红楼梦", "zh_title": "红楼梦", "zh_author": "曹雪芹", "aliases": ["Dream of the Red Chamber"]},
    {"title": "孙子兵法", "zh_title": "孙子兵法", "zh_author": "孙武", "aliases": ["The Art of War"]},
    {"title": "国富论", "zh_title": "国富论", "zh_author": "亚当·斯密",
     "aliases": ["The Wealth of Nations", "Wealth of Nations", "国民财富的性质和原因的研究"]},
    {"title": "论自由", "zh_title": "论自由", "zh_author": "约翰·穆勒",
     "aliases": ["On Liberty", "群己权界论"]},
    {"title": "社会契约论", "zh_title": "社会契约论", "zh_author": "卢梭",
     "aliases": ["The Social Contract", "民约论"]},
    {"title": "君主论", "zh_title": "君主论", "zh_author": "马基雅维利", "aliases": ["The Prince"]},
    {"title": "资本论", "zh_title": "资本论", "zh_author": "卡尔·马克思", "aliases": ["Das Kapital", "Capital"]},
    {"title": "西游记", "zh_title": "西游记", "zh_author": "吴承恩", "aliases": ["Journey to the West"]},
    {"title": "三国演义", "zh_title": "三国演义", "zh_author": "罗贯中",
     "aliases": ["Romance of the Three Kingdoms"]},
    {"title": "水浒传", "zh_title": "水浒传", "zh_author": "施耐庵", "aliases": ["Water Margin"]},
    {"title": "聊斋志异", "zh_title": "聊斋志异", "zh_author": "蒲松龄",
     "aliases": ["Strange Tales from a Chinese Studio"]},
    {"title": "资治通鉴", "zh_title": "资治通鉴", "zh_author": "司马光",
     "aliases": ["Zizhi Tongjian"]},
]

PINYIN_BOOK_TITLES = ("道德经", "论语", "红楼梦", "孙子兵法", "国富论")


def _entry(entries: list[dict], category: str, params: dict, expect: dict) -> None:
    entries.append(
        {
            "id": f"q{len(entries) + 1:03d}",
            "category": category,
            "query": params,
            "expect": expect,
        }
    )


def build_queries() -> list[dict]:
    entries: list[dict] = []

    # 1) title 直搜（40）
    for book in WESTERN:
        _entry(entries, "title", {"q": book["title"]}, {"title": book["title"]})

    # 2) keyword（标题 + 作者）（40）
    for book in WESTERN:
        _entry(
            entries,
            "keyword",
            {"q": f"{book['title']} {book['author']}"},
            {"title": book["title"], "author": book["author"]},
        )

    # 3) author 独搜（30，选取作者在表内唯一的书目）
    author_counts: dict[str, int] = {}
    for book in WESTERN:
        author_counts[book["author"]] = author_counts.get(book["author"], 0) + 1
    single_author_books = [b for b in WESTERN if author_counts.get(b["author"], 0) == 1][:30]
    for book in single_author_books:
        _entry(entries, "author", {"author": book["author"]}, {"title": book["title"], "author": book["author"]})
    # 补齐至 30 道作者题（多作者书目取最具代表性的一部）
    for extra in (
        {"author": "Mark Twain", "title": "The Adventures of Huckleberry Finn"},
        {"author": "Charles Dickens", "title": "A Tale of Two Cities"},
        {"author": "H. G. Wells", "title": "The Time Machine"},
    ):
        if len(single_author_books) >= 30:
            break
        single_author_books.append(extra)
        _entry(entries, "author", {"author": extra["author"]}, {"title": extra["title"], "author": extra["author"]})

    # 4) ISBN（10）
    for book in [b for b in WESTERN if b.get("isbn13")]:
        _entry(entries, "isbn", {"isbn": book["isbn13"]}, {"title": book["title"], "author": book["author"]})

    # 5) year 过滤（30）
    year_books = [b for b in WESTERN if b.get("year") and b["year"] >= 1500][:30]
    for book in year_books:
        _entry(
            entries,
            "year",
            {"title": book["title"], "year_from": book["year"], "year_to": book["year"] + 5},
            {"title": book["title"], "author": book["author"]},
        )

    # 6) 自然语言（30）
    for book in WESTERN[:30]:
        text = f"I want to read {book['title']}, {book['topic']}, written by {book['author']}"
        _entry(entries, "natural", {"q": text}, {"title": book["title"], "author": book["author"]})

    # 7) 中文书名（15 书 × 4 种提问 = 60）：覆盖简体、繁体、译名（别名）
    for book in CHINESE:
        expect = {"title_any": [book["title"], *book["aliases"]]}
        _entry(entries, "chinese", {"q": book["zh_title"]}, expect)
        _entry(entries, "chinese", {"q": f"{book['zh_title']} {book['zh_author']}"}, expect)
        _entry(entries, "chinese", {"title": book["zh_title"]}, expect)
        _entry(entries, "chinese", {"q": f"想读 {book['zh_title']} 这部中国经典著作"}, expect)

    # 8) 拼音检索（5 书 × 2 种写法 = 10）：全拼 与 首字母
    from obs_core.zh import to_pinyin_compact, to_pinyin_initials

    for book in CHINESE:
        if book["zh_title"] not in PINYIN_BOOK_TITLES:
            continue
        expect = {"title_any": [book["title"], *book["aliases"]]}
        _entry(entries, "pinyin", {"q": to_pinyin_compact(book["zh_title"])}, expect)
        _entry(entries, "pinyin", {"q": to_pinyin_initials(book["zh_title"])}, expect)

    return entries


def write_seed(output: str | Path) -> int:
    entries = build_queries()
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for entry in entries:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return len(entries)


if __name__ == "__main__":
    target = Path(__file__).resolve().parents[1] / "queries" / "seed.jsonl"
    count = write_seed(target)
    print(f"wrote {count} queries to {target}")
