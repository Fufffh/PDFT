"""Local pre-translation exclusion of structural PDF regions.

Native-text PDFs: no network calls, no document-specific page numbers.
Coordinates in reports use PyMuPDF's top-left convention.
"""
import collections
import json
import logging
import os
import re
import statistics

import pymupdf

logger = logging.getLogger(__name__)
LABEL = "local_protected_region"
CODE_FONT = re.compile(r"(?:SFTT\d*|CMTT\d*|Courier|Consolas|Menlo|Monaco|Mono|Code|Typewriter)", re.I)
REF_HEADING = re.compile(r"^(?:(?:\d+|[IVX]+)[.\s]+)?(?:references|bibliography|参考文献|引用文献)\s*$", re.I)
APPENDIX = re.compile(r"^(?:appendix\b|appendices\b|supplement(?:ary)?\s+(?:material|information)|附录|[A-Z](?:\s|[.:])\s*[A-Z])", re.I)
CODE_SYNTAX = re.compile(r"(?:^\s*(?:def |class |import |from \w+ import|#|//|return |for .+[:{]|if .+[:{])|\b(?:torch|numpy|np)\.|\w+\s*=\s*\w+[.(]|[{};])")


def _lines(page):
    result = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            spans = line["spans"]
            result.append({"text": "".join(s["text"] for s in spans).strip(),
                           "rect": pymupdf.Rect(line["bbox"]), "spans": spans})
    return sorted(result, key=lambda l: (l["rect"].y0, l["rect"].x0))


def _region(rect, reason):
    return {"bbox": list(rect), "reason": reason}


def _table_regions(page, lines):
    regions = []
    # Booktabs / three-line tables are often missed by grid-only detection.
    groups = []
    for drawing in page.get_drawings():
        for item in drawing["items"]:
            if item[0] != "l":
                continue
            a, b = item[1:3]
            if abs(a.y - b.y) > .6 or abs(a.x - b.x) < 45:
                continue
            x0, x1, y = min(a.x, b.x), max(a.x, b.x), (a.y + b.y) / 2
            group = next((g for g in groups if abs(g[0] - x0) < 3 and abs(g[1] - x1) < 3), None)
            if group is None:
                group = [x0, x1, []]
                groups.append(group)
            group[2].append(y)
    for x0, x1, ys in groups:
        clusters = []
        for y in sorted(set(round(y, 1) for y in ys)):
            if not clusters or y - clusters[-1][-1] > 150:
                clusters.append([])
            clusters[-1].append(y)
        for cluster in clusters:
            if len(cluster) < 3 or cluster[-1] - cluster[0] < 12:
                continue
            rect = pymupdf.Rect(x0 - 2, cluster[0] - 2, x1 + 2, cluster[-1] + 2)
            hits = [l for l in lines if rect.contains(l["rect"].tl + (l["rect"].br - l["rect"].tl) / 2)]
            if len(hits) >= 3:
                regions.append(_region(rect, "table-ruling"))
    # Grid tables with vertical ruling; retain a native detection alternative.
    try:
        for table in page.find_tables().tables:
            if table.row_count >= 2 and table.col_count >= 2:
                cells = [str(c) for row in table.extract() for c in row if c]
                if len(cells) >= 4 and sum(map(len, cells)) >= 12:
                    regions.append(_region(pymupdf.Rect(table.bbox) + (-1, -1, 1, 1), "table-grid"))
    except Exception:
        logger.warning("Native table detection failed on page %s", page.number + 1)
    return regions


def _code_regions(lines):
    groups = []
    for line in lines:
        text = line["text"]
        if not text:
            continue
        mono = sum(len(s["text"]) for s in line["spans"]
                   if CODE_FONT.search(s["font"]) or s.get("flags", 0) & 8)
        if mono / max(1, sum(len(s["text"]) for s in line["spans"])) < .65:
            continue
        rect = line["rect"]
        group = next((g for g in reversed(groups)
                      if -2 <= rect.y0 - g["rect"].y1 <= max(18, rect.height * 1.8)
                      and min(rect.x1, g["rect"].x1) >= max(rect.x0, g["rect"].x0) - 25), None)
        if group is None:
            group = {"rect": pymupdf.Rect(rect), "lines": []}
            groups.append(group)
        group["rect"] |= rect
        group["lines"].append(text)
    regions = []
    for group in groups:
        texts = group["lines"]
        # Multi-line monospace blocks or strong single-line code; not every URL.
        if ((len(texts) >= 3 and sum(map(len, texts)) >= 35)
                or (any(CODE_SYNTAX.search(t) for t in texts) and sum(map(len, texts)) >= 12)):
            regions.append(_region(group["rect"] + (-1, -1, 1, 1), "code-font-syntax"))
    return regions


def detect_regions(pdf):
    all_lines = [_lines(p) for p in pdf]
    result = [[] for _ in pdf]
    repeated = collections.defaultdict(set)
    def key(text):
        return re.sub(r"\s+", " ", re.sub(r"\d+", "#", text.lower())).strip()
    for i, page in enumerate(pdf):
        for line in all_lines[i]:
            rect, text = line["rect"], line["text"]
            # Only outer running matter. Long footnotes are never suppressed.
            if text and len(text) <= 120 and (rect.y1 < page.rect.height * .075 or rect.y0 > page.rect.height * .94):
                repeated[key(text)].add(i)
    in_references = False
    for i, page in enumerate(pdf):
        lines = all_lines[i]
        result[i].extend(_table_regions(page, lines))
        result[i].extend(_code_regions(lines))
        if i == 0:
            abstract = next((l["rect"].y0 for l in lines if re.fullmatch(r"Abstract|摘要", l["text"], re.I)), None)
            if abstract is not None:
                for block in page.get_text("dict")["blocks"]:
                    spans = [s for l in block.get("lines", []) for s in l["spans"]]
                    text = " ".join(s["text"] for s in spans)
                    rect = pymupdf.Rect(block["bbox"])
                    if (spans and rect.y1 < abstract and max(s["size"] for s in spans) < 14
                            and (len(re.findall(r"\b[A-Z][a-z]+\s+[A-Z][a-z]+", text)) >= 2
                                 or re.search(r"\b(?:University|Institute|UC|MBZUAI)\b", text))):
                        result[i].append(_region(rect + (-1, -1, 1, 1), "author-affiliation"))
        start = None
        for line in lines:
            if REF_HEADING.fullmatch(line["text"]):
                # Require bibliographic evidence below, not a table of contents.
                below = [l["text"] for l in lines if l["rect"].y0 > line["rect"].y1]
                if sum(bool(re.match(r"^\[\d+\]", t)) for t in below) >= 2:
                    start = line["rect"].y0
                    in_references = True
                    break
        if in_references:
            top = start if start is not None else 0
            stop = None
            sizes = [s["size"] for l in lines for s in l["spans"] if l["text"]]
            typical = statistics.median(sizes) if sizes else 10
            for n, line in enumerate(lines):
                if line["rect"].y0 <= top + 1:
                    continue
                text = line["text"]
                bold = any(s.get("flags", 0) & 16 for s in line["spans"])
                heading = APPENDIX.match(text) or (re.fullmatch(r"[A-Z]", text) and n + 1 < len(lines))
                if heading and len(text) < 130 and (bold or any(s["size"] > typical * 1.05 for s in line["spans"])):
                    stop = line["rect"].y0 - 1
                    in_references = False
                    break
            bottom = page.rect.height if stop is None else stop
            if bottom > top:
                rect = pymupdf.Rect(0, top, page.rect.width, bottom)
                if any(rect.contains((l["rect"].tl + l["rect"].br) / 2) and l["text"] for l in lines):
                    result[i].append(_region(rect, "references-section"))
        for line in lines:
            rect, text = line["rect"], line["text"]
            edge = rect.y1 < page.rect.height * .075 or rect.y0 > page.rect.height * .94
            page_number = re.fullmatch(r"(?:page\s*)?\d+(?:\s*(?:/|of)\s*\d+)?", text, re.I)
            if (edge and text and len(repeated[key(text)]) >= max(3, len(pdf) // 4)) or (page_number and rect.y0 > page.rect.height * .90):
                result[i].append(_region(rect + (-1, -1, 1, 1), "running-matter"))
    return result


def apply_protection(document, pdf, config):
    if os.environ.get("PDF2ZH_CONTENT_PROTECTION", "1") == "0":
        return
    from babeldoc.format.pdf.document_il.il_version_1 import Box, PageLayout
    regions = detect_regions(pdf)
    table_labels = {"table", "table_text", "table_cell", "table_cell_hybrid", "wired_table_cell", "wireless_table_cell"}
    always = {"figure", "image", "chart", "figure_text", "figure_text_hybrid", "algorithm", "code_algo_hybrid", "reference", "reference_content", "reference_hybrid", "header", "footer", "page_header", "page_footer", "page_header_hybrid", "page_footer_hybrid", "page_number_hybrid"}
    protect_tables = not bool(config.table_model)
    for page in document.page:
        pno = page.page_number
        height = pdf[pno].rect.height
        # Model boxes sometimes start inside the first word (e.g. eval|uation).
        # Snap body boxes to complete native text lines before assigning glyphs.
        native_lines = _lines(pdf[pno])
        for layout in page.page_layout:
            if layout.class_name not in {"plain text", "text", "paragraph", "paragraph_hybrid"}:
                continue
            b = layout.box
            original = pymupdf.Rect(b.x, height-b.y2, b.x2, height-b.y)
            expanded = pymupdf.Rect(original)
            for line in native_lines:
                rect = line["rect"]
                overlap = original & rect
                if overlap.width >= rect.width * .55 and overlap.height >= rect.height * .35:
                    expanded |= rect
            layout.box = Box(expanded.x0, height-expanded.y1, expanded.x1, height-expanded.y0)
        selected = [r for r in regions[pno] if protect_tables or not r["reason"].startswith("table")]
        for layout in list(page.page_layout):
            if layout.class_name in always or (protect_tables and layout.class_name in table_labels):
                b = layout.box
                selected.append(_region(pymupdf.Rect(b.x, height-b.y2, b.x2, height-b.y), "model-" + layout.class_name))
        next_id = max((l.id for l in page.page_layout), default=0) + 1
        for r in selected:
            x0, y0, x1, y1 = r["bbox"]
            page.page_layout.append(PageLayout(box=Box(x0, height-y1, x1, height-y0), id=next_id, conf=1.0, class_name=LABEL))
            next_id += 1
        regions[pno] = selected
        logger.info("Automatic protection: page %s, %s regions: %s", pno+1, len(selected), dict(collections.Counter(r["reason"] for r in selected)))
    report = config.get_working_file_path("content-protection.json")
    report.write_text(json.dumps(regions, ensure_ascii=False, indent=2), encoding="utf-8")
