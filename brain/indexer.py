"""SQLite-индекс с локальными эмбеддингами для семантического поиска."""
import sqlite3
from pathlib import Path

import numpy as np

from . import config
from .messages import t
from .notes import all_notes, parse_note
from .utils import chunk_text

_model = None


def _embedder():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer

        _model = SentenceTransformer(config.EMBED_MODEL)
    return _model


def embed(texts: list[str]) -> np.ndarray:
    model = _embedder()
    return model.encode(texts, normalize_embeddings=True, show_progress_bar=False).astype(np.float32)


def _connect() -> sqlite3.Connection:
    config.ensure_dirs()
    conn = sqlite3.connect(config.DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY,
            path TEXT UNIQUE,
            title TEXT, channel TEXT, url TEXT,
            date_added TEXT, duration TEXT, language TEXT, tags TEXT
        );
        CREATE TABLE IF NOT EXISTS chunks (
            id INTEGER PRIMARY KEY,
            note_id INTEGER REFERENCES notes(id) ON DELETE CASCADE,
            idx INTEGER, text TEXT, embedding BLOB
        );
        """
    )
    return conn


def _note_chunks(note: dict) -> list[str]:
    """Что индексируем: содержательная часть заметки + транскрипт кусками."""
    chunks = []
    if note["body"]:
        chunks.extend(chunk_text(note["body"]))
    if note["transcript"]:
        chunks.extend(chunk_text(note["transcript"]))
    return chunks


def index_note(note: dict, conn: sqlite3.Connection | None = None) -> None:
    own = conn is None
    if own:
        conn = _connect()
    meta = note["meta"]
    path_str = str(note["path"])
    conn.execute("DELETE FROM notes WHERE path = ?", (path_str,))
    cur = conn.execute(
        "INSERT INTO notes (path, title, channel, url, date_added, duration, language, tags) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            path_str,
            str(meta.get("title", "")),
            str(meta.get("channel", "")),
            str(meta.get("url", "")),
            str(meta.get("date_added", "")),
            str(meta.get("duration", "")),
            str(meta.get("language", "")),
            ", ".join(meta.get("tags") or []),
        ),
    )
    note_id = cur.lastrowid
    chunks = _note_chunks(note)
    if chunks:
        vectors = embed(chunks)
        conn.executemany(
            "INSERT INTO chunks (note_id, idx, text, embedding) VALUES (?, ?, ?, ?)",
            [(note_id, i, c, v.tobytes()) for i, (c, v) in enumerate(zip(chunks, vectors))],
        )
    conn.commit()
    if own:
        conn.close()


def index_note_path(path: Path) -> None:
    note = parse_note(path)
    if note:
        index_note(note)


def reindex_all() -> int:
    conn = _connect()
    conn.execute("DELETE FROM chunks")
    conn.execute("DELETE FROM notes")
    conn.commit()
    notes = all_notes()
    for note in notes:
        index_note(note, conn)
        print(t("reindexed_note", name=note["path"].name))
    conn.close()
    return len(notes)


def search(query: str, top_k: int = 8) -> list[dict]:
    """Семантический поиск: top-K чанков по косинусной близости."""
    conn = _connect()
    rows = conn.execute(
        "SELECT c.text, c.embedding, n.title, n.channel, n.url, n.date_added, n.path "
        "FROM chunks c JOIN notes n ON n.id = c.note_id"
    ).fetchall()
    conn.close()
    if not rows:
        return []
    query_vec = embed([query])[0]
    matrix = np.vstack([np.frombuffer(r[1], dtype=np.float32) for r in rows])
    scores = matrix @ query_vec
    order = np.argsort(-scores)[:top_k]
    return [
        {
            "text": rows[i][0],
            "score": float(scores[i]),
            "title": rows[i][2],
            "channel": rows[i][3],
            "url": rows[i][4],
            "date_added": rows[i][5],
            "path": rows[i][6],
        }
        for i in order
    ]


def list_notes() -> list[dict]:
    conn = _connect()
    rows = conn.execute(
        "SELECT date_added, title, channel, tags, url FROM notes ORDER BY date_added DESC"
    ).fetchall()
    conn.close()
    return [
        {"date_added": r[0], "title": r[1], "channel": r[2], "tags": r[3], "url": r[4]}
        for r in rows
    ]


def url_exists(url: str) -> bool:
    conn = _connect()
    row = conn.execute("SELECT 1 FROM notes WHERE url = ?", (url,)).fetchone()
    conn.close()
    return row is not None
