"""Fail-closed structural validation shared by model and document writers."""
import re
from collections import Counter
TOKEN = re.compile(r'⟦(/?)([1-9]\d*)⟧')

class TranslationRejected(ValueError):
    """Fixed codes only: safe for retry diagnostics, never source/model text."""
    def __init__(self, code):
        self.code = code if code in ('untranslated_han', 'untranslated_english', 'writer_contract', 'numeric_contract') else 'response_contract'
        super().__init__(self.code)

# Deliberately conservative lexical evidence, not a script ban or a semantic
# proof. Unknown names (e.g. 王明, 上海) are not rejected just for source overlap.
ORDINARY_HAN = re.compile(r'保持干燥|检验|审核|发运|供应商|交付|货物|收货|验收|纸箱|装箱|付款|交货|违约|不可抗力|争议解决|应当|必须|请勿|禁止|这是|未翻译')
ORDINARY_ENGLISH = re.compile(
    r'\b(?:keep\s+dry|hidden\s+inspection|receiving\s+inspection|synthetic\s+(?:audit|shipment)|'
    r'packing\s+list|bill\s+of\s+lading|customs\s+clearance|'
    r'(?:the\s+)?(?:supplier|buyer|seller|parties)\s+(?:shall|must|will)|'
    r'(?:shall|must)\s+(?:deliver|pay|ship|provide)|'
    r'report\s+damaged\s+cartons|hello\s+world|'
    r'(?:this|that|these|those)\s+(?:is|are|must|shall)|'
    r'please\s+(?:keep|send|deliver|pay|provide))\b', re.I)
QUOTED = re.compile(r'"[^"\n]+"|“[^”\n]+”|«[^»\n]+»|‘[^’\n]+’')
SINGLE_QUOTED = re.compile(r"(?<!\w)'[^'\n]+'(?!\w)")
IDENTIFIER = re.compile(r'https?://[^\s<>]+|www\.[^\s<>]+|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|\b[A-Z][A-Z0-9]*[-_][A-Z0-9_-]*\d[A-Z0-9_-]*\b|<[A-Z][A-Z_]*_\d+>|\{\{[^{}]+\}\}')

def validate_language(source, result, target):
    """Reject recognizable untranslated prose; passing still requires review.

    Source-declared quoted names and identifiers are exempt, not arbitrary
    newly quoted model output. No inference that all Latin/Han is untranslated.
    """
    if target not in ('ru', 'en'):
        return
    original = TOKEN.sub('', source)
    text = TOKEN.sub('', result)
    for protected in QUOTED.findall(original) + SINGLE_QUOTED.findall(original) + IDENTIFIER.findall(original):
        text = text.replace(protected, ' ')
        original = original.replace(protected, ' ')
    if ORDINARY_HAN.search(text):
        raise TranslationRejected('untranslated_han')
    if target == 'ru':
        retained = {' '.join(m.group().lower().split()) for m in ORDINARY_ENGLISH.finditer(original)}
        if any(' '.join(m.group().lower().split()) in retained for m in ORDINARY_ENGLISH.finditer(text)):
            raise TranslationRejected('untranslated_english')

def marker_ids(text):
    stripped = TOKEN.sub('', text)
    if '⟦' in stripped or '⟧' in stripped:
        raise ValueError('malformed formatting marker')
    active = None
    ids = []
    for match in TOKEN.finditer(text):
        close, ident = match.groups()
        if close:
            if active != ident:
                raise ValueError('unbalanced formatting marker')
            active = None
        else:
            if active is not None or ident in ids:
                raise ValueError('nested or duplicate formatting marker')
            active = ident
            ids.append(ident)
    if active is not None:
        raise ValueError('unclosed formatting marker')
    return ids

def validate_text(source, result):
    if not isinstance(result, str) or not result.strip():
        raise ValueError('empty translation')
    if marker_ids(source) != marker_ids(result):
        raise ValueError('formatting markers changed')
    if not TOKEN.sub('', result).strip():
        raise ValueError('empty translated content')
    placeholders = r'<[A-Z][A-Z_]*_\d+>|\{\{[^{}]+\}\}'
    if Counter(re.findall(placeholders, source)) != Counter(re.findall(placeholders, result)):
        raise ValueError('protected placeholders changed')
