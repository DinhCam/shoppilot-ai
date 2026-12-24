"""Tier 1 local ML comment pre-filter (scikit-learn TF-IDF + LogisticRegression, $0 LLM cost)."""

from __future__ import annotations

import re
import unicodedata

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import FeatureUnion, Pipeline

from app.schemas.domain import IntentType

# Compact, high-signal Vietnamese livestream training corpus (no accents + accented + teencode)
_TRAINING_DATA: list[tuple[str, str]] = [
    # Pure engagement / noise -> skip LLM ($0)
    ("dep qua co oi", IntentType.ENGAGEMENT),
    ("xinh qua shop oi", IntentType.ENGAGEMENT),
    ("tim tim", IntentType.ENGAGEMENT),
    ("da chia se live", IntentType.ENGAGEMENT),
    ("chao co lan nha", IntentType.ENGAGEMENT),
    ("hello shop", IntentType.ENGAGEMENT),
    ("up bai giup co", IntentType.ENGAGEMENT),
    ("cham", IntentType.ENGAGEMENT),
    (".", IntentType.ENGAGEMENT),
    ("hay qua", IntentType.ENGAGEMENT),
    ("co mac dep ghe", IntentType.ENGAGEMENT),
    ("xin chao ca nha", IntentType.ENGAGEMENT),
    ("thả tim cho cô", IntentType.ENGAGEMENT),
    ("chúc cô bán đắt hàng nhé", IntentType.ENGAGEMENT),
    ("ok shop", IntentType.ENGAGEMENT),
    ("hihi", IntentType.ENGAGEMENT),
    ("quá xuất sắc luôn", IntentType.ENGAGEMENT),
    # Order intent
    ("AT01 1 trang M 0912345678", IntentType.ORDER),
    ("chot AT05 2 den L", IntentType.ORDER),
    ("lay em 1 cai AT08 hong M", IntentType.ORDER),
    ("dat ma AT12 do do size L", IntentType.ORDER),
    ("cho minh 1 ao AT01 be L 0988111222", IntentType.ORDER),
    ("chot don AT18 2XL den", IntentType.ORDER),
    ("don don them 1 cai AT05 trang M nha co", IntentType.ORDER),
    ("lay 2 ao AT01 1 trang 1 den sz M", IntentType.ORDER),
    ("e lay ma AT12 mau trang size S", IntentType.ORDER),
    ("chốt em 1 cái AT05 xanh rêu L", IntentType.ORDER),
    # Product / size / shipping inquiry
    ("55kg cao 1m60 mac size gi co", IntentType.INQUIRY),
    ("ship tinh bao nhieu vay shop", IntentType.INQUIRY),
    ("ma AT05 con mau den size L khong", IntentType.INQUIRY),
    ("ao nay vai gi co mat khong", IntentType.INQUIRY),
    ("co duoc kiem tra hang khong shop", IntentType.INQUIRY),
    ("gia ao AT08 bao nhieu tien", IntentType.INQUIRY),
    ("co freeship khong a", IntentType.INQUIRY),
    ("68kg mac XL vua ko shop", IntentType.INQUIRY),
    ("ao co bi xu long khong co", IntentType.INQUIRY),
    ("con mau hong phan khong", IntentType.INQUIRY),
    # Cancel / change
    ("huy don giup em nha", IntentType.CANCEL_OR_CHANGE),
    ("doi sang mau den size XL giup e", IntentType.CANCEL_OR_CHANGE),
    ("bo cai mau trang lay mau be", IntentType.CANCEL_OR_CHANGE),
    ("cho em sua lai size L", IntentType.CANCEL_OR_CHANGE),
    # Complaint / bargaining -> escalate to owner
    ("ao bi rach duong may roi shop oi", IntentType.COMPLAINT),
    ("giao sai mau roi doi tra sao vay", IntentType.COMPLAINT),
    ("bot gia di co lay 5 cai fix gia", IntentType.COMPLAINT),
    ("hang loi khieu nai hoan tien", IntentType.COMPLAINT),
]

_SKU_OR_PHONE_RE = re.compile(r"\b(at\s*\d{1,3}|0\d{8,9}|size\s*[smlx2]+|sz\s*[smlx2]+|\d+\s*kg)\b", re.IGNORECASE)


def _normalize_vi(text: str) -> str:
    s = unicodedata.normalize("NFD", (text or "").strip().lower())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", s)


class LocalCommentFilter:
    """Fast CPU classifier (TF-IDF word+char n-grams + LogisticRegression) to filter engagement noise."""

    def __init__(self) -> None:
        self._pipeline = Pipeline(
            [
                (
                    "features",
                    FeatureUnion(
                        [
                            ("word", TfidfVectorizer(ngram_range=(1, 2), min_df=1)),
                            ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=1)),
                        ]
                    ),
                ),
                ("clf", LogisticRegression(max_iter=500, C=3.0)),
            ]
        )
        texts = [_normalize_vi(t) for t, _ in _TRAINING_DATA]
        labels = [str(lbl) for _, lbl in _TRAINING_DATA]
        self._pipeline.fit(texts, labels)

    def predict(self, text: str) -> tuple[IntentType, float]:
        norm = _normalize_vi(text)
        if not norm or len(norm) <= 2:
            return IntentType.ENGAGEMENT, 0.99

        probs = self._pipeline.predict_proba([norm])[0]
        classes = list(self._pipeline.classes_)
        best_idx = int(probs.argmax())
        label = IntentType(classes[best_idx])
        confidence = float(probs[best_idx])

        # Safety guardrail: never drop comments containing an SKU, phone number, size, or weight!
        if label == IntentType.ENGAGEMENT and _SKU_OR_PHONE_RE.search(norm):
            return IntentType.ORDER, 0.65

        return label, confidence

    def should_skip_llm(self, text: str, threshold: float = 0.72) -> tuple[bool, float]:
        """Return (True, confidence) if comment is pure engagement noise and can skip Gemini."""
        intent, conf = self.predict(text)
        if intent == IntentType.ENGAGEMENT and conf >= threshold:
            return True, conf
        return False, conf


local_comment_filter = LocalCommentFilter()
