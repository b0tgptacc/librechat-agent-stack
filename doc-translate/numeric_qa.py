"""Conservative occurrence-preserving numeric QA (not semantic approval).

Dates: Gregorian YYYY-MM-DD, D.M.YYYY, Russian genitive or English full
month names with four-digit year, Chinese YYYY年M月D日. Other date forms
remain opaque, exact strings; invalid dates are not repaired.
See NUMERIC_POLICY.md for quantity/identifier/reference boundaries.
"""
from collections import Counter
from datetime import date
from decimal import Decimal
import re

_TOKEN = re.compile(r'<[^<>\s]+>|\{\{[^{}\s]+\}\}|⟦/?\d+⟧')
_MONTHS = {m: i for i, m in enumerate('января февраля марта апреля мая июня июля августа сентября октября ноября декабря'.split(), 1)}
_MONTHS.update({m: i for i, m in enumerate('january february march april may june july august september october november december'.split(), 1)})
_DATE = re.compile(r'(?<![A-Za-z0-9_./-])(?:[0-9]{4}[-/.][0-9]{1,2}[-/.][0-9]{1,2}|[0-9]{1,2}[./-][0-9]{1,2}[./-][0-9]{2,4}|[0-9]{1,2}\s+[А-Яа-яЁёA-Za-z]+\s+[0-9]{4}|[A-Za-z]+\s+[0-9]{1,2},?\s+[0-9]{4}|[0-9]{4}年[0-9]{1,2}月[0-9]{1,2}日)(?![A-Za-z0-9_/-])')
_IDENTIFIER = re.compile(r'(?<![A-Za-zА-Яа-яЁё0-9_])[A-Za-zА-Яа-яЁё0-9]+(?:[-_./−][A-Za-zА-Яа-яЁё0-9]+)*(?![A-Za-zА-Яа-яЁё0-9_])')
_OPAQUE_NUMBER = re.compile(r'(?<![0-9])[-+−]?[.,][0-9]+|\d+')
_NUMBER = re.compile(r'[-+−]?[0-9]+(?:[.,][0-9]+)*(?:[ \u00a0\u202f][0-9]{3})*(?:[.,][0-9]+)*')
# Bounded note-label grammar, not a detector for arbitrary Roman letters.
_NOTE_REFERENCE = re.compile(
    r'(?m)^(?P<id>[0-9]{1,3}|[ivxlcdm]{1,8})[ \t]{0,8}'
    r'(?=[A-ZА-ЯЁ\u3400-\u9fff])'
    r'(?=[^\n]{0,80}(?:\b(?:footnote|endnote|сноска)\b|脚注|尾注))')
_HEADING_REFERENCE = re.compile(
    r'(?m)(?<=[ \t\u3400-\u9fff])(?P<id>[0-9]{1,3}[ \t]{0,8}[ivxlcdm]{1,8})[ \t]*$')

def _references(text, enabled=None):
    """Only source-proven structural families may consume target markers.

    Note labels are line-initial and within 80 characters of a known label.
    Mixed digit/Roman heading suffixes are line-final after whitespace/CJK,
    never inside an ASCII SKU. Identity and multiplicity are exact; only
    horizontal spacing varies. Unknown forms are not silently stripped.
    """
    found = []
    for family, pattern in [('note', _NOTE_REFERENCE), ('heading', _HEADING_REFERENCE)]:
        if enabled is not None and family not in enabled:
            continue
        if enabled is not None and family == 'heading':
            # A source-proven heading suffix may fuse to translated letters.
            # Source recognition stays narrow: SKU1i is still an exact ID.
            pattern = re.compile(r'(?m)(?<=[ \tA-Za-zА-Яа-яЁё\u3400-\u9fff])(?P<id>[0-9]{1,3}[ \t]{0,8}[ivxlcdm]{1,8})[ \t]*$')
        def consume(match):
            identity = re.sub(r'[ \t]', '', match['id'])
            found.append((family + ':' + identity, family + ':' + identity))
            return ' ' * len(match[0])
        text = pattern.sub(consume, text)
    return text, found
_ORDINAL = re.compile(r'(?<![A-Za-z0-9_-])([0-9]+)(?:st|nd|rd|th)(?![A-Za-z0-9_])')
_CODE_LABEL = re.compile(r'(?:\b(?:HS|HTS|SKU|ID|code|container)|артикул|код|контейнер|编号|货号)\s*[:№#-]?\s*$', re.I)
# Strong labels declare values in either case. Generic code/container words
# require an explicit colon/hash/numero separator, not merely adjacency in prose.
# Legacy bare HS/product-code fields are bounded to a complete line and a
# capitalized value; lowercase values remain supported with explicit separators.
# This is a field grammar, not NLP: arbitrary labels cannot establish a source
# ID. Once established, exact tokens are counted regardless of translated label.
_ALPHA_CODE_LABEL = re.compile(
    r'(?<![\w./−-])(?:(?P<strong>SKU|ID|артикул)(?:(?![\w./−-])|(?=-[ \t]))|'
    r'(?P<chinese>编号|货号)|'
    r'(?P<field>HS(?:\s+code)?|HTS(?:\s+code)?|product\s+code|'
    r'код\s+(?:товара|ТН\s+ВЭД))(?=$|[\s:：№#])|'
    r'(?P<generic>code|container|код|контейнер)(?![\w./−-]))', re.I)

def _alpha_declarations(text):
    labels = list(_ALPHA_CODE_LABEL.finditer(text))
    values = set()
    for label in labels:
        suffix = text[label.end():]
        separator = re.match(r'[ \t]*[:：№#][ \t]*', suffix)
        # A single hyphen is a separator only for strong labels, with
        # horizontal whitespace on at least one side; never split SKU-ABC.
        if separator is None and label['strong']:
            separator = re.match(r'(?:[ \t]+-[ \t]*|-[ \t]+)', suffix)
        gap = separator or re.match(r'[ \t]*', suffix)
        start = label.end() + gap.end()
        value = _IDENTIFIER.match(text, start)
        if value is None or re.search(r'[0-9]', value[0]):
            continue
        if any(other.start() <= start < other.end() for other in labels):
            continue
        explicit = separator is not None
        strong = label['strong'] and gap.end() > 0
        chinese = label['chinese'] is not None
        legacy_field = (label['field'] and gap.end() > 0
                        and not text[:label.start()].split('\n')[-1].strip()
                        and not text[value.end():].split('\n')[0].strip()
                        and value[0].isupper())
        if explicit or strong or chinese or legacy_field:
            values.add(value[0])
    return values

def _number_key(raw):
    unsigned = raw.lstrip('+-−')
    # Leading zero identities are never numeric-normalized.
    if re.match(r'0[0-9]', unsigned):
        return ('opaque', raw)
    compact = re.sub(r'[ \u00a0\u202f]', '', raw).replace('−', '-')
    if '.' in compact and ',' in compact:
        decimal = '.' if compact.rfind('.') > compact.rfind(',') else ','
        grouping = ',' if decimal == '.' else '.'
        pattern = r'[-+]?[1-9][0-9]{0,2}(?:' + re.escape(grouping) + r'[0-9]{3})+' + re.escape(decimal) + r'[0-9]+'
        if not re.fullmatch(pattern, compact):
            return ('opaque', raw)
        compact = compact.replace(grouping, '').replace(decimal, '.')
    elif ',' in compact or '.' in compact:
        sep = ',' if ',' in compact else '.'
        pieces = compact.split(sep)
        # One separator with three trailing digits is locale-ambiguous.
        if len(pieces) != 2 or len(pieces[1]) == 3:
            return ('opaque', raw)
        compact = compact.replace(',', '.')
    return ('decimal', Decimal(compact))

def _date_key(raw):
    try:
        if re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', raw):
            y, m, d = map(int, raw.split('-'))
        elif re.fullmatch(r'[0-9]{1,2}\.[0-9]{1,2}\.[0-9]{4}', raw):
            d, m, y = map(int, raw.split('.'))
        elif re.fullmatch(r'[0-9]{4}年[0-9]{1,2}月[0-9]{1,2}日', raw):
            y, m, d = map(int, re.findall(r'[0-9]+', raw))
        else:
            parts = raw.lower().replace(',', '').split()
            if parts[0] in _MONTHS:
                month, d, y = parts
            else:
                d, month, y = parts
            m = _MONTHS[month]
            d, y = int(d), int(y)
        return date(y, m, d).isoformat()
    except (ValueError, KeyError):
        return 'opaque:' + raw

def _inventory(text, proven_alpha=()):
    result = {'tokens': [], 'dates': [], 'numbers': [], 'identifiers': []}
    def consume(kind, key):
        def callback(match):
            raw = match.group()
            result[kind].append((key(raw), raw))
            return ' ' * len(raw)
        return callback
    text = _TOKEN.sub(consume('tokens', lambda x: x), text)
    def calendar(match):
        raw = match.group()
        if _CODE_LABEL.search(text[:match.start()]):
            result['identifiers'].append((raw, raw))
        else:
            result['dates'].append((_date_key(raw), raw))
        return ' ' * len(raw)
    text = _DATE.sub(calendar, text)
    text = _ORDINAL.sub(lambda m: m[1] + ' ' * (len(m[0]) - len(m[1])), text)
    alpha_values = _alpha_declarations(text) | set(proven_alpha)
    def identifier(match):
        raw = match.group()
        if raw in alpha_values:
            result['identifiers'].append((raw, raw))
            return ' ' * len(raw)
        if re.fullmatch(r'[0-9]+-(?:й|я|е|ый|ая|ое|го|му|ой|ом|ые|ых|ми)', raw):
            digits = raw.split('-')[0]
            return digits + ' ' * (len(raw) - len(digits))
        if re.search(r'[0-9]', raw) and (re.search(r'[A-Za-zА-Яа-яЁё]', raw) or '/' in raw or '_' in raw or '-' in raw or '−' in raw):
            result['identifiers'].append((raw, raw))
            return ' ' * len(raw)
        return raw
    text = _IDENTIFIER.sub(identifier, text)
    ratio = re.compile(
        r'(?<![0-9.,])(?:(?P<value>' + _NUMBER.pattern + r')[ \t]*(?P<unit>[%％‰‱]|percent(?:s)?\b|процент(?:ов|а)?\b)|'
        r'(?P<prefix>百分之|千分之|万分之)[ \t]*(?P<pvalue>' + _NUMBER.pattern + r'))', re.I)
    def ratio_value(match):
        raw = match.group()
        unit = match['unit'] or match['prefix']
        unit = '‰' if unit in ('‰', '千分之') else '‱' if unit in ('‱', '万分之') else '%'
        result['numbers'].append((('ratio', unit, _number_key(match['value'] or match['pvalue'])), raw))
        return ' ' * len(raw)
    text = ratio.sub(ratio_value, text)
    # Preserve unsupported standalone rate symbols rather than silently dropping them.
    text = re.sub(r'[%％‰‱]', consume('tokens', lambda x: 'unit:' + ('%' if x == '％' else x)), text)
    def opaque(match):
        raw = match.group()
        if raw.lstrip('+-−').startswith(('.', ',')) or not raw.isascii():
            result['numbers'].append((('opaque', raw), raw))
            return ' ' * len(raw)
        return raw
    text = _OPAQUE_NUMBER.sub(opaque, text)
    for match in _NUMBER.finditer(text):
        raw = match.group()
        if _CODE_LABEL.search(text[:match.start()]):
            result['identifiers'].append((raw, raw))
        else:
            result['numbers'].append((_number_key(raw), raw))
    return result

def compare_numeric(source: str, target: str) -> dict:
    """Return PASS/FAIL and missing_/extra_ occurrence lists.

    Known reference loss/change/duplication always FAILS, never review-only.
    PASS means only this deterministic contract passed; visual/linguistic
    approval is still required. No mutation, I/O, model calls or global state.
    """
    source_text, source_refs = _references(source)
    families = {key.split(':', 1)[0] for key, _ in source_refs}
    target_text, target_refs = _references(target, families)
    left = _inventory(source_text)
    proven_alpha = {key for key, _ in left['identifiers'] if not re.search(r'[0-9]', key)}
    right = _inventory(target_text, proven_alpha)
    left['references'], right['references'] = source_refs, target_refs
    result = {}
    for kind in left:
        for prefix, original, other in [('missing', left, right), ('extra', right, left)]:
            remaining = Counter(k for k, _ in other[kind])
            absent = []
            for key, raw in original[kind]:
                if remaining[key]:
                    remaining[key] -= 1
                else:
                    absent.append(raw)
            result[prefix + '_' + kind] = absent
    result['status'] = 'FAIL' if any(result.values()) else 'PASS'
    result['references'] = {'source': [raw for _, raw in source_refs],
                            'target': [raw for _, raw in target_refs]}
    return result
