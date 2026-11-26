"""Detect untranslated English prose and retry before PDF composition."""
import logging
import re

logger = logging.getLogger(__name__)
STOP = set("the a an and or but with without to of for from by as at in on is are was were be been this these that those which we our it its however than while into within can may must has have across through".split())


def structure_tokens(text):
    """Preserve formula associations and style nesting, not just token counts."""
    return re.findall(r"<[^>]+>|\{v\d+\}", text)


def unfinished_prose(text):
    text = re.sub(r"<code\b[^>]*>.*?</code>", " ", text, flags=re.S | re.I)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"<[^>]+>|\{v\d+\}", " ", text)
    for match in re.finditer(r"[A-Za-z][A-Za-z0-9'’-]*(?:[\s.,;:()/-]+[A-Za-z][A-Za-z0-9'’-]*){4,}", text):
        words = re.findall(r"[A-Za-z]+", match.group())
        if len(words) >= 6 and sum(w.lower() in STOP for w in words) >= 2:
            return True
    return False


def repair_incomplete_translation(engine, source, output, language, formula_hints=None):
    # Audit operand roles in comparisons involving a separate compute budget.
    plain_source = re.sub(r"<[^>]+>", "", source)
    plain_output = re.sub(r"<[^>]+>", "", output)
    if (str(language).lower().startswith('zh') and 'outperforms' in plain_source
            and 'FLOPS' in plain_source and len(re.findall(r"\{v\d+\}", source)) >= 3
            and re.search(r"在\s*\{v\d+\}\s*下优于|优于\s*\{v\d+\}\s*FLOPS", plain_output)):
        import json
        prompt = (
            "Audit this Chinese academic translation for a numerical relationship error. "
            "In 'A outperforms B at C FLOPS', A and B are compared configurations and C is the compute budget, "
            "not another compared configuration. Correct their roles in the Chinese prose. "
            "Keep every formula placeholder and style tag exactly unchanged and in its original order. "
            "You can change prose inside style tags to say A优于B，此时计算预算为C FLOPS. "
            "Return only the complete corrected Chinese paragraph, no JSON or explanation.\n"
            f"FORMULA BINDINGS:\n{json.dumps(formula_hints or {}, ensure_ascii=False)}\n"
            f"SOURCE:\n{source}\nCANDIDATE:\n{output}"
        )
        candidate = engine.llm_translate(prompt, rate_limit_params={"request_json_mode": False}).strip()
        if structure_tokens(candidate) == structure_tokens(source) and candidate.strip():
            output = candidate
            logger.info("Numerical relationship audit corrected operand/budget associations")
    if not str(language).lower().startswith('zh') or not unfinished_prose(output):
        return output
    expected = structure_tokens(source)
    for attempt in range(2):
        prompt = (
            "You are a precise English-to-Simplified-Chinese academic translator. "
            "The previous translation left full English sentences untranslated. Translate EVERY natural-language sentence, "
            "including text inside style tags, into Simplified Chinese. Keep technical names/acronyms as needed, "
            "but do not retain English prose. Preserve ALL style tags and {vN} placeholders exactly, in the same order. "
            "Keep formula placeholders adjacent to the correct quantities and comparison operators; preserve numerical meaning. "
            "Do not omit or summarize any sentence. Output only the complete translated paragraph, no JSON, no Markdown fences. "
            f"Verification attempt: {attempt + 1}.\nSOURCE:\n{source}"
        )
        candidate = engine.llm_translate(prompt, rate_limit_params={"request_json_mode": False}).strip()
        candidate = re.sub(r"^```[^\n]*\n|\n```$", "", candidate)
        if candidate.strip() and structure_tokens(candidate) == expected and not unfinished_prose(candidate):
            logger.info("Translation completeness check repaired an untranslated English passage")
            return candidate
    logger.warning("Translation completeness check still found English prose after two retries")
    return output
