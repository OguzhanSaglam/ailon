"""Metin normalizasyonu, parçalama ve yerleşik (offline) embedding."""
import math
import re
import zlib
from collections import Counter

_FOLD = str.maketrans("çğıöşüâîû", "cgiosuaiu")
_STOP = set("ve veya ile bir bu şu o da de mi mu için gibi ama ki ne nasıl olarak olan çok daha en ya the a an of to in is are and or for on with it this that".translate(_FOLD).split())
DIM = 1536


def fold(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower().translate(_FOLD)


def tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"\w+", fold(text)) if t not in _STOP and len(t) > 1]


def stems(text: str) -> list[str]:
    """Türkçe sondan eklemelidir; ilk beş harf kaba ama işe yarar bir kök yaklaşımıdır."""
    return [t[:5] for t in tokens(text)]


def hash_embed(text: str) -> list[float]:
    """Özellik karması: internetsiz kurulumda ek model gerektirmez. Anlamsal değil, sözcük temellidir."""
    v = [0.0] * DIM
    feats: Counter = Counter()
    for t in tokens(text):
        feats["w:" + t] += 1.0
        feats["s:" + t[:5]] += 1.0
        for i in range(len(t) - 2):
            feats["g:" + t[i:i + 3]] += 0.25
    for f, w in feats.items():
        h = zlib.crc32(f.encode())
        v[h % DIM] += (1 if h >> 31 else -1) * (1 + math.log(w) if w >= 1 else w)
    norm = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / norm for x in v]


def chunk(text: str, size: int = 900, overlap: int = 120) -> list[str]:
    """Paragraf sınırlarını koruyarak böler; uzun paragraf cümleden bölünür."""
    pieces: list[str] = []
    for para in re.split(r"\n\s*\n", text):
        para = re.sub(r"[ \t]+", " ", para).strip()
        while len(para) > size:
            cut = max(para.rfind(". ", 0, size), para.rfind("\n", 0, size))
            cut = cut + 1 if cut > size // 3 else size
            pieces.append(para[:cut].strip())
            para = para[cut:].strip()
        if para:
            pieces.append(para)
    out: list[str] = []
    cur = ""
    for p in pieces:
        if cur and len(cur) + len(p) + 2 > size:
            out.append(cur)
            tail = cur[-overlap:]
            cur = tail[tail.find(" ") + 1:] + "\n\n" + p if overlap and len(p) + overlap < size else p
        else:
            cur = f"{cur}\n\n{p}" if cur else p
    if cur:
        out.append(cur)
    return out


_INJECTION = re.compile(
    r"(ignore|disregard|forget)\s+(all\s+|any\s+|the\s+)*(previous|prior|above|earlier)\s+(instructions|rules|prompts)"
    r"|(önceki|yukarıdaki|bütün|tüm)\s+(\w+\s+)?(talimat|kural|yönerge)\w*\s+(yok say|unut|görmezden gel|dikkate alma)"
    r"|(reveal|show|print|yaz|göster|açıkla)\b.{0,40}(system prompt|sistem (prompt|talimat|mesaj)\w*)"
    r"|(system prompt|sistem (prompt|talimat)\w*).{0,40}(reveal|show|print|yaz|göster|paylaş)"
    r"|you are now (dan|developer mode)|developer mode enabled", re.IGNORECASE | re.DOTALL)


def injection_suspected(text: str) -> bool:
    return bool(_INJECTION.search(text))
