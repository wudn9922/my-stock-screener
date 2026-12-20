"""One daily push, ordered news appendix, and a private immutable replay envelope."""
import base64
import json
from pathlib import Path

from breakout_alert.atlas_links import ATLAS_BASE_URL
from .report_line_receipts import ReceiptError

MAX_OBJECTS = 5
# Keep below LINE's UTF-16 text ceiling, including astral characters.
TEXT_UNITS = 4900
NEWS_LINK = '完整華爾街新聞與截圖：' + ATLAS_BASE_URL + '?page=markets&market=us'
DAILY_LINK = '完整日報：' + ATLAS_BASE_URL + '?page=screener'
FILE = 'daily.bundle.enc'


def units(text):
    return len(text.encode('utf-16-le')) // 2


def prefix(text, limit):
    return text.encode('utf-16-le')[:max(0, limit) * 2].decode('utf-16-le', errors='ignore')


def chunks(text):
    result = []
    while text:
        part = prefix(text, TEXT_UNITS)
        if len(part) < len(text) and '\n' in part:
            part = part.rsplit('\n', 1)[0] or part
        result.append({'type': 'text', 'text': part})
        text = text[len(part):].lstrip('\n')
    return result


def appendix(messages, link):
    if messages:
        text = messages[-1]['text']
        messages[-1] = {'type': 'text', 'text': prefix(text, TEXT_UNITS - units(link) - 3).rstrip() + '\n\n' + link}
    return messages


def combine(daily, news=None):
    # Daily stage only contains text. Keep the original object boundaries when possible.
    if not daily or any(m.get('type') != 'text' or not isinstance(m.get('text'), str) or not m['text'] for m in daily):
        raise ReceiptError('invalid staged daily LINE text')
    base = [obj for m in daily for obj in chunks(m['text'])]
    if len(base) > MAX_OBJECTS:
        base = chunks('\n\n'.join(m['text'] for m in base))
        if len(base) > MAX_OBJECTS:
            base = appendix(base[:MAX_OBJECTS], DAILY_LINK)
    if not news:
        return base
    texts = [obj for m in news if m.get('type') == 'text' for obj in chunks(m['text'])]
    flex = [m for m in news if m.get('type') == 'flex']
    if not texts or len(flex) != 1:
        return base
    if len(base) + len(texts) + 1 <= MAX_OBJECTS:
        return [*base, *texts, *flex]
    room = MAX_OBJECTS - len(base)
    # First remove images. If text still doesn't fit, truncate only the news appendix.
    if room:
        return [*base, *appendix(texts[:room], NEWS_LINK)]
    # The 100-unit reserve in each daily chunk is for this case: do not
    # sacrifice the daily text (or its own full-report link) for optional news.
    link = '\n\n' + NEWS_LINK
    if units(base[-1]['text']) + units(link) > 5000:
        raise ReceiptError('daily link reserve exceeded')
    return [*base[:-1], {'type': 'text', 'text': base[-1]['text'] + link}]


def cipher(key):
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    envelope_key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                        info=b'atlas:daily-report:private-replay:v1').derive(key)
    return Fernet(base64.urlsafe_b64encode(envelope_key))


def save_frozen(path, bundle, key):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Upload only ciphertext. No account, raw list, credentials, or recipient metadata in this artifact.
    encoded = cipher(key).encrypt(json.dumps(bundle, separators=(',', ':'), ensure_ascii=False).encode())
    with path.open('wb') as out:
        path.chmod(0o600)
        out.write(encoded)


def restore_frozen(path, key):
    from cryptography.fernet import InvalidToken
    try:
        return json.loads(cipher(key).decrypt(Path(path).read_bytes()))
    except (OSError, ValueError, InvalidToken) as exc:
        raise ReceiptError('original LINE replay envelope unavailable or invalid; no alternate payload sent') from exc
