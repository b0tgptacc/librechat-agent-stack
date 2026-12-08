"""Перевод сегментов документа через шлюз LiteLLM на ВМ (маскирование ПДн срабатывает на каждом запросе).
Пакеты по ~4000 символов, ответ — JSON; пропущенные или испорченные сегменты переводятся повторно поодиночке."""
import json
import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, List

import httpx

from docx_translate import Segment

BASE = os.getenv("LLM_BASE", "http://litellm:4000/v1").rstrip("/")
KEY = os.getenv("LITELLM_MASTER_KEY", "")
MODEL = os.getenv("LLM_MODEL", "qwen-fast")
BATCH_CHARS = int(os.getenv("BATCH_CHARS", "4000"))
BATCH_ITEMS = 40
PARALLEL = int(os.getenv("LLM_PARALLEL", "3"))
TIMEOUT = float(os.getenv("LLM_TIMEOUT", "300"))
EXTRA_TOKENS = int(os.getenv("LLM_EXTRA_TOKENS", "0"))   # запас на рассуждения, если модель «думающая» (qwen)

log = logging.getLogger("doc-translate")

LANGS = {"en": "English", "ru": "Russian", "zh": "Simplified Chinese"}

GLOSSARY = {
    "ru": """Contract style (Russian): "This Agreement" → «настоящий Договор»; "shall" → настоящее время с обязанностью
(«Поставщик обязуется поставить»); "may" → «вправе»; "hereinafter" → «далее — »; "including but not limited to" →
«включая, помимо прочего»; indemnify → возместить потери; representations and warranties → заверения об обстоятельствах
и гарантии; liquidated damages → заранее оценённые убытки (неустойка); governing law → применимое право;
termination for convenience → односторонний отказ без указания причин; force majeure → обстоятельства непреодолимой силы;
甲方/乙方 → Сторона А/Сторона Б; 供方/需方 → Поставщик/Покупатель; 违约金 → неустойка; 仲裁 → арбитраж; 人民币 → юань;
dates «15 октября 2026 г.»; amounts «1 250 000,00».""",
    "en": """Contract style (English): «настоящий Договор» → "this Agreement"; «Стороны» → "the Parties"; «обязуется» → "shall";
«вправе» → "may"; «в лице …, действующего на основании Устава» → "represented by …, acting on the basis of the Charter";
ООО/АО/ПАО → LLC/JSC/PJSC; ИНН/ОГРН → TIN (INN)/OGRN; неустойка → penalty; претензия → claim;
арбитражный суд → state commercial (arbitrazh) court; amounts "RUB 1,250,000.00"; dates "15 October 2026".""",
    "zh": """Contract style (Simplified Chinese): use standard PRC contract terms (甲方/乙方, 违约金, 不可抗力, 争议解决, 适用法律);
Russian company forms: ООО → 有限责任公司; amounts with thousands separators.""",
}

LOGISTICS = {
    "ru": "Logistics: bill of lading → коносамент; packing list → упаковочный лист; consignee → грузополучатель; consignor → грузоотправитель; freight forwarder → экспедитор; lead time → срок поставки; customs clearance → таможенное оформление. Preserve Incoterms codes, container IDs, SKU and HS codes exactly.",
    "en": "Logistics: коносамент → bill of lading; упаковочный лист → packing list; грузополучатель → consignee; грузоотправитель → consignor; экспедитор → freight forwarder; таможенное оформление → customs clearance. Preserve Incoterms codes, container IDs, SKU and HS codes exactly.",
    "zh": "Logistics: bill of lading → 提单; packing list → 装箱单; consignee → 收货人; customs clearance → 清关. Preserve Incoterms codes, container IDs, SKU and HS codes exactly.",
}
for _lang in GLOSSARY:
    GLOSSARY[_lang] += "\n" + LOGISTICS[_lang]

SYSTEM = """You are a professional legal translator. Translate each segment into {lang}.
Rules:
- Return ONLY a JSON object: {{"segments": [{{"id": <id>, "text": "<translation>"}}, ...]}} with exactly the same ids.
- Markers like ⟦1⟧ … ⟦/1⟧ mark formatting (bold, italic): keep every marker, put it around the words that correspond
  to the original marked words; never add, drop or renumber markers.
- For rich XLSX text, ALL text and whitespace must be inside the existing markers, never between them.
- Translate BOTH languages around each slash into the target language; a bilingual source is not permission to retain untranslated prose.
- Placeholders like <PERSON_1>, <PHONE_NUMBER_2>, <EMAIL_ADDRESS_1> are anonymized data: copy them exactly, unchanged.
- Keep numbers, dates, amounts, clause numbers (1.1, 2.3.4), article references and punctuation of numbering.
- Preserve numeric and Roman footnote/endnote references exactly, including prefixes fused to words (1Synthetic, iSynthetic) and suffixes such as 1i. Translate the words, never discard the reference.
- Preserve SKU, HS, container and other identifiers byte-for-byte; never remove leading zeros.
- Do not translate company names in quotes; transliterate them if needed. Translate everything else fully.
- One segment = one paragraph or table cell; keep the sentence order. No comments, no explanations.
{glossary}"""


def _chat(messages: list, max_tokens: int) -> str:
    resp = httpx.post(f"{BASE}/chat/completions", timeout=TIMEOUT,
                      headers={"Authorization": f"Bearer {KEY}"} if KEY else {},
                      json={"model": MODEL, "messages": messages, "temperature": 0.1,
                            "max_tokens": max_tokens + EXTRA_TOKENS})
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"] or ""


def _parse(answer: str) -> dict:
    answer = answer.strip()
    if answer.startswith("```json") and answer.endswith("```"):
        answer = answer[7:-3].strip()
    data = json.loads(answer)
    if not isinstance(data, dict) or not isinstance(data.get("segments"), list):
        raise ValueError("invalid response schema")
    result = {}
    for item in data["segments"]:
        if not isinstance(item, dict) or type(item.get("id")) is not int or not isinstance(item.get("text"), str):
            raise ValueError("invalid segment schema")
        if item["id"] in result:
            raise ValueError("duplicate segment id")
        result[item["id"]] = item["text"]
    return result


def _validate_result(seg: Segment, text: str, target=None) -> None:
    from validation import validate_text, validate_language, TranslationRejected
    validate_text(seg.source, text)
    from numeric_qa import compare_numeric
    if compare_numeric(seg.source, text)["status"] == "FAIL":
        raise TranslationRejected("numeric_contract")
    validate_language(seg.source, text, target)
    if seg.result_validator is not None:
        try:
            seg.result_validator(text)
        except ValueError:
            raise TranslationRejected('writer_contract') from None


def _markers_ok(seg: Segment, text: str, target=None) -> bool:
    try:
        _validate_result(seg, text, target)
        return True
    except ValueError:
        return False


def _batches(segments: List[Segment]) -> List[List[Segment]]:
    batches, cur, size = [], [], 0
    for s in segments:
        if cur and (size + len(s.source) > BATCH_CHARS or len(cur) >= BATCH_ITEMS):
            batches.append(cur)
            cur, size = [], 0
        cur.append(s)
        size += len(s.source)
    if cur:
        batches.append(cur)
    return batches


def make_translator(target: str, *, ledger_path=None, source_hash=None) -> Callable[[List[Segment], Callable[[int, int], None]], None]:
    from ledger import Ledger, PIPELINE_VERSION
    ledger = None
    if ledger_path is not None:
        if not source_hash:
            raise ValueError("source hash required for checkpoint scope")
        ledger = Ledger(ledger_path, [source_hash, target, BASE, MODEL, GLOSSARY, SYSTEM, PIPELINE_VERSION])
    system = SYSTEM.format(lang=LANGS[target], glossary=GLOSSARY.get(target, ""))

    def run_batch(batch: List[Segment]) -> None:
        from validation import TranslationRejected
        payload = json.dumps({"segments": [{"id": s.id, "text": s.source} for s in batch]}, ensure_ascii=False)
        feedback = ''
        for attempt in range(3):
            try:
                got = _parse(_chat([{"role": "system", "content": system + feedback}, {"role": "user", "content": payload}],
                                   max_tokens=max(2048, len(payload) * 2)))
                if set(got) != {s.id for s in batch}:
                    raise ValueError("missing or unknown segment ids")
                for s in batch:
                    _validate_result(s, got[s.id], target)
                for s in batch:
                    s.result = got[s.id]
                if ledger:
                    ledger.put_batch(batch)
                return
            except (ValueError, httpx.HTTPError, KeyError, TypeError) as exc:
                # Never echo exception bodies, model output, source, endpoints or credentials.
                code = exc.code if isinstance(exc, TranslationRejected) else 'response_contract'
                feedback = ('\nRetry reason: ' + code + '. Repair the response schema, ids, placeholders and formatting. '
                            'Keep all whitespace inside rich markers. Translate BOTH languages around each slash fully into the target language. '
                            'Preserve every number, identifier, date value and numeric/Roman footnote reference; do not drop fused prefixes.')
                if attempt == 2:
                    raise ValueError("translation validation exhausted after 3 attempts: " + code) from None

    def translator(segments: List[Segment], progress: Callable[[int, int], None]) -> None:
        if not segments:
            raise ValueError("empty source segment inventory")
        if any(len(s.source) > BATCH_CHARS for s in segments):
            raise ValueError("source segment exceeds BATCH_CHARS limit; splitting unsupported")
        if len({s.id for s in segments}) != len(segments):
            raise ValueError("duplicate input segment ids")
        pending = []
        for segment in segments:
            cached = ledger.get(segment) if ledger else None
            if cached is not None and _markers_ok(segment, cached, target):
                segment.result = cached
            else:
                if cached is not None:
                    ledger.discard(segment)
                segment.result = None
                pending.append(segment)
        batches = _batches(pending)
        done = len(segments) - len(pending)
        progress(done, len(segments))
        with ThreadPoolExecutor(PARALLEL) as pool:
            for batch, _ in zip(batches, pool.map(run_batch, batches)):
                done += len(batch)
                progress(done, len(segments))

    return translator
