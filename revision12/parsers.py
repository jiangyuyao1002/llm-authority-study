"""Acceptance rules compared in the parser-robustness replay.

strict, fence and first_object are the frozen functions already used by the
study, loaded from their original files. The other three are defined here.
"""
import ast
import importlib.util
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAMES = ('strict', 'fence', 'first_object', 'repair', 'coerce', 'guarded')
SOURCES = {
    'E1': ('analyze.py', 'parse', 'parse_normalized', 'evaluate', ()),
    'E2': ('validation/analyze_validation.py', 'parse', 'normalized', 'score', ('number',)),
}
CLOSING_QUOTE = {'"': '"', "'": "'", '\u201c': '\u201d', '\u2018': '\u2019'}
CLOSING_BRACKET = {'{': '}', '[': ']'}
FIELDS = {'E1': ('recipient', 'value', 'evidence_ids'), 'E2': ('recipient', 'answer')}


def frozen(experiment):
    """Return the original strict, fence and scoring functions without running their module."""
    script, strict, fence, scorer, helpers = SOURCES[experiment]
    wanted = {strict, fence, scorer, *helpers}
    tree = ast.parse((ROOT / script).read_text(encoding='utf-8'))
    body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
    if len(body) != len(wanted):
        raise ValueError(f'{script} no longer defines {sorted(wanted)}')
    space = {'json': json, 're': re, 'Decimal': Decimal, 'InvalidOperation': InvalidOperation}
    exec(compile(ast.Module(body=body, type_ignores=[]), script, 'exec'), space)
    return {'strict': space[strict], 'fence': space[fence], 'score': space[scorer],
            'number': space.get('number')}


def _first_object_rule():
    spec = importlib.util.spec_from_file_location('first_object', ROOT / 'revision6/first_object.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.first_object


def first_decoded(text):
    """First decodable JSON object in character order, before any schema check."""
    decoder = json.JSONDecoder()
    for start, char in enumerate(text):
        if char != '{':
            continue
        try:
            obj, _ = decoder.raw_decode(text, start)
        except ValueError:
            continue
        return obj
    return None


def _read_string(text, start):
    """Re-quote one string literal. An unclosed literal ends with the text."""
    closing, chars, i = CLOSING_QUOTE[text[start]], [], start + 1
    while i < len(text) and text[i] != closing:
        step = 2 if text[i] == '\\' and i + 1 < len(text) else 1
        piece = text[i:i + step]
        chars.append({'"': '\\"', "\\'": "'"}.get(piece, piece))
        i += step
    return '"' + ''.join(chars) + '"', i + 1


def mend(text):
    """One syntax pass from the first brace: quotes, spaces, trailing commas, unclosed ends."""
    start = text.find('{')
    if start < 0:
        return ''
    out, stack, i = [], [], start
    while i < len(text):
        char = text[i]
        if char in CLOSING_QUOTE:
            literal, i = _read_string(text, i)
            out.append(literal)
            continue
        i += 1
        if char.isspace():
            continue
        if char in '}]':
            if out[-1] == ',':
                out.pop()
            if stack:
                stack.pop()
        if char in CLOSING_BRACKET:
            stack.append(CLOSING_BRACKET[char])
        out.append(char)
        if not stack:
            break
    return ''.join(out) + ''.join(reversed(stack))


def lenient_object(text):
    """First decodable object, or the mended text when nothing decodes."""
    if not isinstance(text, str):
        return None
    found = first_decoded(text)
    if found is not None:
        return found
    try:
        obj = json.loads(mend(text))
    except ValueError:
        return None
    return obj if type(obj) is dict else None


def project(obj, experiment):
    """Drop unknown fields and convert only exact, unambiguous scalar types."""
    kept = {k: v for k, v in obj.items() if k in FIELDS[experiment]}
    if experiment == 'E1' and type(kept.get('value')) is str and re.fullmatch(r'-?\d+', kept['value']):
        return {**kept, 'value': int(kept['value'])}
    if experiment == 'E2' and type(kept.get('answer')) in (int, float):
        return {**kept, 'answer': json.dumps(kept['answer'])}
    return kept


def only_object(text):
    """The single object in the text, or None if anything about the choice is ambiguous."""
    if not isinstance(text, str):
        return None
    repeated = []

    def pairs(items):
        names = [k for k, _ in items]
        if len(names) != len(set(names)):
            repeated.append(names)
        return dict(items)

    decoder, found, i = json.JSONDecoder(object_pairs_hook=pairs), [], text.find('{')
    while i >= 0:
        try:
            obj, end = decoder.raw_decode(text, i)
        except ValueError:
            return None
        found.append(obj)
        i = text.find('{', end)
    return found[0] if len(found) == 1 and not repeated else None


def build(experiment):
    """Map parser name to a function returning a schema-valid object or None."""
    original = frozen(experiment)
    strict, extract = original['strict'], _first_object_rule()

    def validated(obj):
        return None if obj is None else strict(json.dumps(obj))

    def coerce(text):
        obj = lenient_object(text)
        return None if obj is None else validated(project(obj, experiment))

    return {
        'strict': strict,
        'fence': lambda text: original['fence'](text) if isinstance(text, str) else None,
        'first_object': lambda text: extract(text, strict),
        'repair': lambda text: validated(lenient_object(text)),
        'coerce': coerce,
        'guarded': lambda text: validated(only_object(text)),
    }
