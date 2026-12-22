import logging
import os
import re
import threading
from shellsense.core.config import MODEL_PATH

logger = logging.getLogger(__name__)

_SHUT_DOWN = re.compile(r"\bshut\s*down\b|\bshut\b(?=.*\bdown\b)")
_SHUT_DOWN_FILLER = re.compile(
    r"\b(?:please|can|could|you|now|immediately|down|the|my|this|pc|computer|laptop|desktop|system|windows|machine)\b"
)


def shut_down_intent(text: str):
    """Intent of a "shut down ..." request, or None when the text is not one.

    The model was trained on "shutdown" and reads the two-word form as "quit ShellSense".
    """
    text = text.lower().strip()
    if not _SHUT_DOWN.search(text):
        return None
    if re.search(r"\bshell\s*sense\b|\b(?:app|program)\b", text):
        return "QUIT_PROGRAM"
    rest = _SHUT_DOWN_FILLER.sub(" ", _SHUT_DOWN.sub(" ", text)).strip(" .!?,")
    if not rest:
        return "POWER_OFF"
    if re.match(r"(?:in|at|after|later|tonight|tomorrow)\b|\d", rest):
        return "SHUTDOWN_TIMER"
    return "NEUTRAL"  # "don't shut down", "shut down chrome": never guess a power action


_shared_brain = None
_shared_lock = threading.Lock()


def get_brain():
    """One shared BrainService per process, so the model is held in RAM once."""
    global _shared_brain
    with _shared_lock:
        if _shared_brain is None:
            _shared_brain = BrainService()
        return _shared_brain


class BrainService:
    def __init__(self, model_path=MODEL_PATH):
        self.model_path = model_path
        self.vectorizer = None
        self.le = None
        self.clf = None
        self.is_loaded = False
        self._lock = threading.Lock()
        self._load_attempted = False

    def _load_model_unlocked(self):
        self._load_attempted = True
        try:
            if not self.model_path or not os.path.exists(self.model_path):
                logger.error(f"Model file not found at {self.model_path}")
                self.is_loaded = False
                return

            import joblib
            # Force PyInstaller to package scikit-learn and its submodules
            import sklearn
            import sklearn.feature_extraction.text
            import sklearn.preprocessing
            import sklearn.neural_network

            self.vectorizer, self.le, self.clf = joblib.load(self.model_path)
            self.is_loaded = True
            logger.info(f"Model loaded successfully from {self.model_path}")
        except Exception as e:
            logger.error(f"Error loading model from {self.model_path}: {e}")
            self.vectorizer = None
            self.le = None
            self.clf = None
            self.is_loaded = False

    def load_model(self):
        with self._lock:
            if self.is_loaded:
                return
            self._load_model_unlocked()

    def is_healthy(self) -> bool:
        return self.is_loaded

    def predict(self, text):
        intent = shut_down_intent(text) if isinstance(text, str) else None
        if intent:
            return intent, 1.0

        with self._lock:
            if not self.is_loaded and not self._load_attempted:
                self._load_model_unlocked()

            if not self.is_loaded or self.vectorizer is None or self.clf is None or self.le is None:
                logger.warning("Prediction attempted while BrainService model is unavailable.")
                return "MODEL_UNAVAILABLE", 0.0

            if not isinstance(text, str) or not text.strip():
                return "NEUTRAL", 0.0

            try:
                text_vec = self.vectorizer.transform([text.lower()])
                probs = self.clf.predict_proba(text_vec)[0]
                max_prob = float(max(probs))
                prediction_id = self.clf.predict(text_vec)[0]
                intent = self.le.inverse_transform([prediction_id])[0]
                return intent, max_prob
            except Exception as e:
                logger.error(f"Prediction failed: {e}")
                return "MODEL_UNAVAILABLE", 0.0
