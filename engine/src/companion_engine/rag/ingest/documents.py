"""文档解析与切分：章节为一级边界，段落为基本单位。"""

import json
import re
from pathlib import Path

from ..models import Chunk, Document
from ..store import fingerprint, now_iso

MAX_CHUNK_CHARS = 800
MIN_PARAGRAPH_CHARS = 40
PARSE_VERSION = "2"
SENTENCE = re.compile(r"[^。！？；!?;\n]+[。！？；!?;\n]?")
META_LINE = re.compile(r"^(标准名|别名|标题|类别|来源|修订|版本|核对日期)\s*[：:]\s*(.*)$")
UNKNOWN = "未知"


def _split_metadata(body: str) -> tuple[dict[str, str], str]:
    """读取章节开头连续的元数据行，正文里后来的「来源：」保持原样。"""
    lines = body.splitlines()
    index = 0
    while index < len(lines) and not lines[index].strip():
        index += 1
    metadata: dict[str, str] = {}
    while index < len(lines):
        match = META_LINE.match(lines[index].strip())
        if not match:
            break
        metadata[match.group(1)] = match.group(2).strip()
        index += 1
        while index < len(lines) and not lines[index].strip():
            index += 1
    return metadata, "\n".join(lines[index:]).strip()


def _aliases(value: str) -> list[str]:
    parts = re.split(r"[,，、;；/]", value or "")
    return [part.strip() for part in parts if part.strip() and part.strip() not in (UNKNOWN, "无")]


def parse_entries(markdown: str) -> list[dict[str, str]]:
    """只取章节开头的结构化条目，供词典等派生索引复用同一套解析规则。

    返回标准名、别名、类别、来源和章节标题；正文为空的条目不入库，
    与 ``parse_markdown`` 保持一致。
    """
    _, sections = split_sections(markdown)
    entries: list[dict[str, str]] = []
    for heading, raw_body in sections:
        meta, body = _split_metadata(raw_body)
        name = meta.get("标准名", "").strip()
        if not name or not body:
            continue
        entries.append({
            "name": name,
            "aliases": _aliases(meta.get("别名", "")),
            "category": meta.get("类别", "").strip() or "指南",
            "source_url": meta.get("来源", "").strip(),
            "heading": heading,
        })
    return entries


def split_sections(markdown: str) -> tuple[str, list[tuple[str, str]]]:
    lines = markdown.splitlines()
    title = ""
    sections: list[tuple[str, str]] = []
    heading = ""
    body: list[str] = []

    def flush():
        text = "\n".join(body).strip()
        if heading or text:
            sections.append((heading, text))

    for line in lines:
        if line.startswith("# ") and not title:
            title = line[2:].strip()
            continue
        if line.startswith("## "):
            flush()
            heading = line[3:].strip()
            body = []
            continue
        body.append(line)
    flush()
    return title, sections


def split_paragraphs(body: str) -> list[str]:
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", body) if part.strip()]
    merged: list[str] = []
    for paragraph in paragraphs:
        if merged and len(merged[-1]) < MIN_PARAGRAPH_CHARS:
            merged[-1] = merged[-1] + "\n" + paragraph
        else:
            merged.append(paragraph)
    return merged


def split_long(paragraph: str, limit: int = MAX_CHUNK_CHARS) -> list[str]:
    if len(paragraph) <= limit:
        return [paragraph]
    sentences = [match.group(0).strip() for match in SENTENCE.finditer(paragraph) if match.group(0).strip()]
    parts: list[str] = []
    current = ""
    for sentence in sentences:
        while len(sentence) > limit:
            if current:
                parts.append(current)
                current = ""
            parts.append(sentence[:limit])
            sentence = sentence[limit:]
        if len(current) + len(sentence) > limit:
            parts.append(current)
            current = sentence
        else:
            current += sentence
    if current:
        parts.append(current)
    # 相邻块保留一句重叠，保证断句处语义连续
    overlapped: list[str] = []
    for index, part in enumerate(parts):
        if index and parts[index - 1]:
            previous = SENTENCE.findall(parts[index - 1]) or [parts[index - 1]]
            part = previous[-1] + part
        overlapped.append(part)
    return overlapped


def estimate_tokens(text: str) -> int:
    return max(1, int(len(text) / 1.5))


def parse_markdown(
    markdown: str,
    *,
    game_id: str,
    rel_path: str,
    title: str,
    source: str,
    version: str = "",
    extra: dict | None = None,
    source_hash: str | None = None,
) -> tuple[Document, list[Chunk]]:
    doc_title, sections = split_sections(markdown)
    document_id = "k-" + fingerprint(game_id, rel_path)
    document = Document(
        document_id=document_id,
        game_id=game_id,
        title=doc_title or title,
        source=rel_path,
        source_hash=source_hash or fingerprint(markdown),
        version=version,
        kind="guide",
        created_at=now_iso(),
        updated_at=now_iso(),
    )
    chunks: list[Chunk] = []
    ordinal = 0
    for heading, raw_body in sections:
        meta, body = _split_metadata(raw_body)
        if not body:
            continue
        entry_name = meta.get("标准名") or heading or doc_title or title
        entry_title = meta.get("标题") or heading or doc_title or title
        aliases = _aliases(meta.get("别名", ""))
        entry_version = meta.get("版本", "").strip() or UNKNOWN
        revision = meta.get("修订", "").strip() or UNKNOWN
        source_url = meta.get("来源", "").strip()
        checked_at = meta.get("核对日期", "").strip()
        category = meta.get("类别", "").strip() or "指南"
        heading_path = [doc_title] if doc_title else []
        if heading and heading != doc_title:
            heading_path.append(heading)
        if not heading_path:
            heading_path.append(entry_title)
        chunk_meta = {
            **(extra or {}),
            "heading_path": heading_path,
            "source": source,
            "source_url": source_url,
            "entry_name": entry_name,
            "title": entry_title,
            "category": category,
            "aliases": aliases,
            "revision": revision,
            "version": entry_version,
            "checked_at": checked_at,
            "parse_version": PARSE_VERSION,
        }
        chapter_id: str | None = None
        for paragraph in split_paragraphs(body):
            for piece in split_long(paragraph):
                chunk_id = f"{document_id}:{ordinal}"
                chunks.append(Chunk(
                    chunk_id=chunk_id,
                    document_id=document_id,
                    game_id=game_id,
                    ord=ordinal,
                    content=piece,
                    heading=" / ".join(heading_path),
                    parent_id=None if chapter_id is None else chapter_id,
                    token_count=estimate_tokens(piece),
                    metadata=json.dumps(chunk_meta, ensure_ascii=False),
                ))
                chapter_id = chunk_id if chapter_id is None else chapter_id
                ordinal += 1
    return document, chunks
