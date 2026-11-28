import logging
import os
import threading
from shellsense.core.config import MODEL_PATH

logger = logging.getLogger(__name__)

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
