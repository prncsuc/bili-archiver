"""Portable, byte-bounded finished-video names; temporary streams keep their names."""
import re
import unicodedata


def clean(value, budget):
    text = unicodedata.normalize('NFC', str(value or ''))
    text = ''.join('_' if unicodedata.category(c).startswith('C') else c for c in text)
    text = re.sub(r'[\\/:*?"<>|]', '_', text)
    text = re.sub(r'\s+', ' ', text).strip(' .')
    text = text.encode('utf-8')[:budget].decode('utf-8', errors='ignore').rstrip(' .') or 'untitled'
    if re.fullmatch(r'(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', text):
        text = '_' + text
    return text


def video_name(title, identifier, extension, page=None, part=None):
    if extension not in ('.mp4', '.mkv', '.webm'):
        raise ValueError('不支持的成品视频扩展名')
    suffix = ' [' + clean(identifier, 48) + ']'
    if page is not None:
        suffix = f' - P{int(page):03d}' + (' ' + clean(part, 45) if part else '') + suffix
    budget = 235 - len((suffix + extension).encode('utf-8'))
    return clean(title or identifier, budget) + suffix + extension
