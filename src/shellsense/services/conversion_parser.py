import re
import urllib.request
import urllib.parse
import urllib.error
import json
import threading
import os
import datetime
from shellsense.core.logger import logger
from shellsense.core.config import USER_DIR
from shellsense.services.phrasing import normalize_conversion, parse_translation_request

# Currency rates cache relative to USD (1.0 USD = X Currency)
STATIC_CURRENCY_RATES = {
    "USD": 1.0,
    "EUR": 0.92,
    "GBP": 0.79,
    "INR": 83.50,
    "JPY": 157.00,
    "CAD": 1.37,
    "AUD": 1.51,
    "CNY": 7.25,
    "SGD": 1.35,
    "CHF": 0.89,
    "AED": 3.67,
    "SAR": 3.75,
    "QAR": 3.64, "KWD": 0.31, "BHD": 0.376, "OMR": 0.385,
    "KRW": 1380.0, "MXN": 19.5, "BRL": 5.5, "ZAR": 18.0, "NZD": 1.65, "HKD": 7.8,
    "SEK": 10.0, "NOK": 10.5, "DKK": 6.9, "PLN": 3.8, "RUB": 90.0, "TRY": 40.0,
    "THB": 33.0, "MYR": 4.4, "IDR": 16300.0, "PKR": 280.0, "BDT": 122.0, "LKR": 300.0,
    "NPR": 134.0, "ILS": 3.5, "PHP": 57.0, "VND": 25500.0, "EGP": 50.0
}

CURRENCY_RATES = STATIC_CURRENCY_RATES.copy()
# Seed shipped with the app (read-only); live updates go to the user data folder,
# because the install folder may not be writable (e.g. Program Files).
BUNDLED_RATES_FILE = os.path.join(os.path.dirname(__file__), "currency_rates.json")
RATES_FILE = os.path.join(USER_DIR, "currency_rates.json")
_rates_loaded = False
_rates_lock = threading.Lock()

def load_cached_rates():
    for path in (BUNDLED_RATES_FILE, RATES_FILE):  # user file last so it wins
        if not os.path.exists(path):
            continue
        try:
            with open(path, 'r', encoding='utf-8') as f:
                cached = json.load(f)
                if isinstance(cached, dict):
                    CURRENCY_RATES.update(cached)
        except Exception as e:
            logger.warning(f"Error loading cached currency rates: {e}")

def rates_age_note() -> str:
    """Empty when rates are fresh (<2 days); else says how old they are."""
    mtimes = []
    for path in (RATES_FILE, BUNDLED_RATES_FILE):
        try:
            mtimes.append(os.path.getmtime(path))
        except OSError:
            pass
    if not mtimes:
        return " (approx. offline rates)"
    mtime = max(mtimes)
    import time
    if time.time() - mtime < 2 * 86400:
        return ""
    return f" (rates from {datetime.date.fromtimestamp(mtime).isoformat()})"

def fetch_live_rates_async():
    def fetch():
        import time
        # Do not spam network if cache is fresh (< 24 hours old)
        try:
            if os.path.exists(RATES_FILE) and (time.time() - os.path.getmtime(RATES_FILE) < 86400):
                return
        except Exception:
            pass

        max_retries = 2
        for attempt in range(max_retries):
            try:
                url = 'https://open.er-api.com/v6/latest/USD'
                req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
                with urllib.request.urlopen(req, timeout=3.0) as response:
                    data = json.loads(response.read().decode())
                    if data.get('result') == 'success':
                        rates = data.get('rates', {})
                        updated = {code: float(rates[code]) for code in CURRENCY_RATES if code in rates and rates[code]}
                        CURRENCY_RATES.update(updated)
                        try:
                            with open(RATES_FILE, 'w', encoding='utf-8') as f:
                                json.dump(updated, f)
                        except Exception:
                            pass
                        break 
            except Exception as e:
                try:
                    from shellsense.core.logger import logger
                    logger.debug(f"Live currency rates fetch attempt {attempt + 1} failed: {e}")
                except Exception:
                    pass
                if attempt < max_retries - 1:
                    time.sleep(1.0)
    
    thread = threading.Thread(target=fetch, daemon=True)
    thread.start()

def ensure_rates_loaded():
    global _rates_loaded
    if not _rates_loaded:
        with _rates_lock:
            if not _rates_loaded:
                load_cached_rates()
                fetch_live_rates_async()
                _rates_loaded = True

# Timezones relative to UTC with standard and DST pairs
TIMEZONE_OFFSETS = {
    "UTC": 0.0, "GMT": 0.0,
    "EST": -5.0, "EDT": -4.0,
    "PST": -8.0, "PDT": -7.0,
    "MST": -7.0, "MDT": -6.0,
    "CST": -6.0, "CDT": -5.0,
    "AKST": -9.0, "AKDT": -8.0,
    "HST": -10.0, "HDT": -9.0,
    "NST": -3.5, "NDT": -2.5,
    "IST": 5.5,
    "PKT": 5.0,
    "BST": 1.0,
    "BDT": 6.0,
    "CET": 1.0, "CEST": 2.0,
    "EET": 2.0, "EEST": 3.0,
    "WET": 0.0, "WEST": 1.0,
    "JST": 9.0,
    "KST": 9.0,
    "BJT": 8.0, "HKT": 8.0, "SGT": 8.0,
    "AEST": 10.0, "AEDT": 11.0,
    "ACST": 9.5, "ACDT": 10.5,
    "AWST": 8.0,
    "NZST": 12.0, "NZDT": 13.0,
    "GST": 4.0, "MSK": 3.0, "SAST": 2.0, "EAT": 3.0, "WAT": 1.0, "ICT": 7.0, "PHT": 8.0,
    "WIB": 7.0, "BRT": -3.0, "NZ": 12.0,
}


def _eu_dst(now_utc) -> bool:
    """EU summer time: last Sunday of March 01:00 UTC to last Sunday of October 01:00 UTC."""
    def last_sunday(year, month):
        d = datetime.date(year, month, 31 if month in (3, 10) else 30)
        return d - datetime.timedelta(days=(d.weekday() + 1) % 7)
    y = now_utc.year
    start = datetime.datetime.combine(last_sunday(y, 3), datetime.time(1), tzinfo=datetime.timezone.utc)
    end = datetime.datetime.combine(last_sunday(y, 10), datetime.time(1), tzinfo=datetime.timezone.utc)
    return start <= now_utc < end

def get_tz_offset(tz_name: str):
    tz = tz_name.upper()
    if tz in ("UK", "CE", "EE"):          # DST-aware regions (London, Paris/Berlin, Athens/Helsinki)
        base = {"UK": 0.0, "CE": 1.0, "EE": 2.0}[tz]
        return base + (1.0 if _eu_dst(datetime.datetime.now(datetime.timezone.utc)) else 0.0)
    if tz in ("ET", "CT", "MT", "PT", "AET", "AT"):
        try:
            from zoneinfo import ZoneInfo
            iana_map = {
                "ET": "America/New_York",
                "CT": "America/Chicago",
                "MT": "America/Denver",
                "PT": "America/Los_Angeles",
                "AET": "Australia/Sydney",
                "AT": "Australia/Sydney",
            }
            now = datetime.datetime.now(ZoneInfo(iana_map[tz]))
            off = now.utcoffset()
            if off is not None:
                return off.total_seconds() / 3600.0
        except Exception:
            pass
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        year = now_utc.year
        start_day = 14 - (datetime.date(year, 3, 1).weekday() + 1) % 7
        start_dst = datetime.datetime(year, 3, start_day, 7, 0, tzinfo=datetime.timezone.utc)
        end_day = 7 - (datetime.date(year, 11, 1).weekday() + 1) % 7
        end_dst = datetime.datetime(year, 11, end_day, 6, 0, tzinfo=datetime.timezone.utc)
        is_dst = start_dst <= now_utc < end_dst
        
        if tz == "ET": return -4.0 if is_dst else -5.0
        if tz == "CT": return -5.0 if is_dst else -6.0
        if tz == "MT": return -6.0 if is_dst else -7.0
        if tz == "PT": return -7.0 if is_dst else -8.0
        if tz in ("AET", "AT"):
            oct_day = 7 - (datetime.date(year, 10, 1).weekday() + 1) % 7
            apr_day = 7 - (datetime.date(year, 4, 1).weekday() + 1) % 7
            start_au = datetime.datetime(year, 10, oct_day, 16, 0, tzinfo=datetime.timezone.utc)
            end_au = datetime.datetime(year, 4, apr_day, 16, 0, tzinfo=datetime.timezone.utc)
            is_au_dst = (now_utc >= start_au) or (now_utc < end_au)
            return 11.0 if is_au_dst else 10.0

    return TIMEZONE_OFFSETS.get(tz)

def format_converted_value(converted: float) -> str:
    if converted == 0:
        return "0"
    if converted.is_integer() and abs(converted) < 1e12:
        return str(int(converted))
    abs_val = abs(converted)
    if abs_val < 0.0001 or abs_val >= 1e6:
        if 1e-6 <= abs_val < 0.0001:
            fixed = f"{converted:.8f}".rstrip('0').rstrip('.')
            if fixed and fixed != "-0" and fixed != "0":
                return fixed
        return f"{converted:.6g}"
    res = f"{converted:.4f}".rstrip('0').rstrip('.')
    return res if res else "0"

# Physical unit configurations
UNIT_CATEGORIES = {
    "length": {
        "base": "m",
        "factors": {
            "m": 1.0, "meter": 1.0, "meters": 1.0,
            "km": 1000.0, "kilometer": 1000.0, "kilometers": 1000.0,
            "cm": 0.01, "centimeter": 0.01, "centimeters": 0.01,
            "mm": 0.001, "millimeter": 0.001, "millimeters": 0.001,
            "mile": 1609.344, "miles": 1609.344, "mi": 1609.344,
            "yard": 0.9144, "yards": 0.9144, "yd": 0.9144,
            "foot": 0.3048, "feet": 0.3048, "ft": 0.3048,
            "inch": 0.0254, "inches": 0.0254, "in": 0.0254
        }
    },
    "area": {
        "base": "sq_m",
        "factors": {
            "sq_m": 1.0, "sq m": 1.0, "m2": 1.0, "m^2": 1.0, "square meter": 1.0, "square meters": 1.0,
            "sq_km": 1000000.0, "sq km": 1000000.0, "km2": 1000000.0, "km^2": 1000000.0, "square kilometer": 1000000.0, "square kilometers": 1000000.0,
            "sq_ft": 0.092903, "sq ft": 0.092903, "ft2": 0.092903, "ft^2": 0.092903, "square foot": 0.092903, "square feet": 0.092903,
            "sq_yard": 0.836127, "sq yard": 0.836127, "yard2": 0.836127, "square yard": 0.836127, "square yards": 0.836127,
            "sq_mile": 2589988.11, "sq mile": 2589988.11, "mile2": 2589988.11, "square mile": 2589988.11, "square miles": 2589988.11,
            "acre": 4046.85642, "acres": 4046.85642,
            "hectare": 10000.0, "hectares": 10000.0, "ha": 10000.0
        }
    },
    "volume": {
        "base": "l",
        "factors": {
            "l": 1.0, "liter": 1.0, "liters": 1.0, "litre": 1.0, "litres": 1.0,
            "ml": 0.001, "milliliter": 0.001, "milliliters": 0.001,
            "gal": 3.78541, "gallon": 3.78541, "gallons": 3.78541,
            "qt": 0.946353, "quart": 0.946353, "quarts": 0.946353,
            "pt": 0.473176, "pint": 0.473176, "pints": 0.473176,
            "cup": 0.236588, "cups": 0.236588,
            "fl_oz": 0.0295735, "fl oz": 0.0295735, "fluid ounce": 0.0295735, "fluid ounces": 0.0295735, "floz": 0.0295735
        }
    },
    "weight": {
        "base": "g",
        "factors": {
            "g": 1.0, "gram": 1.0, "grams": 1.0,
            "kg": 1000.0, "kilogram": 1000.0, "kilograms": 1000.0,
            "lb": 453.59237, "lbs": 453.59237, "pound": 453.59237, "pounds": 453.59237,
            "oz": 28.3495231, "ounce": 28.3495231, "ounces": 28.3495231,
            "ton": 907184.74, "tons": 907184.74
        }
    },
    "speed": {
        "base": "mps",
        "factors": {
            "m/s": 1.0, "mps": 1.0, "meter per second": 1.0, "meters per second": 1.0,
            "km/h": 0.277778, "kmh": 0.277778, "kilometer per hour": 0.277778, "kilometers per hour": 0.277778,
            "mph": 0.44704, "mile per hour": 0.44704, "miles per hour": 0.44704,
            "knot": 0.514444, "knots": 0.514444, "kt": 0.514444
        }
    },
    "pressure": {
        "base": "pa",
        "factors": {
            "pa": 1.0, "pascal": 1.0, "pascals": 1.0,
            "kpa": 1000.0, "kilopascal": 1000.0, "kilopascals": 1000.0,
            "bar": 100000.0, "bars": 100000.0,
            "psi": 6894.75729, "pound per square inch": 6894.75729, "pounds per square inch": 6894.75729,
            "atm": 101325.0, "atmosphere": 101325.0, "atmospheres": 101325.0
        }
    },
    "power": {
        "base": "w",
        "factors": {
            "w": 1.0, "watt": 1.0, "watts": 1.0,
            "kw": 1000.0, "kilowatt": 1000.0, "kilowatts": 1000.0,
            "hp": 745.699872, "horsepower": 745.699872
        }
    }
}


# Extra units people commonly ask for (kept next to the base table so one lookup serves all)
UNIT_CATEGORIES["length"]["factors"].update({"nmi": 1852.0})
UNIT_CATEGORIES["weight"]["factors"].update({
    "mg": 0.001, "tonne": 1_000_000.0, "quintal": 100_000.0, "stone": 6350.29318})
UNIT_CATEGORIES["volume"]["factors"].update({
    "tbsp": 0.0147868, "tsp": 0.00492892, "fl oz": 0.0295735})
UNIT_CATEGORIES["area"]["factors"].update({
    "cent": 40.4686, "guntha": 101.17141})          # South-Asian land units (1 cent = 435.56 sq ft)
UNIT_CATEGORIES["pressure"]["factors"].update({"mmhg": 133.322})
UNIT_CATEGORIES["energy"] = {"base": "j", "factors": {
    "j": 1.0, "kj": 1000.0, "cal": 4.184, "kcal": 4184.0, "kwh": 3_600_000.0, "btu": 1055.06}}
UNIT_CATEGORIES["number"] = {"base": "unit", "factors": {
    "thousand": 1e3, "lakh": 1e5, "million": 1e6, "crore": 1e7, "billion": 1e9}}
# Data uses 1024 steps (what Windows shows for memory and files)
UNIT_CATEGORIES["data"] = {"base": "byte", "factors": {
    "bit": 0.125, "byte": 1.0, "kb": 1024.0, "mb": 1024.0 ** 2, "gb": 1024.0 ** 3, "tb": 1024.0 ** 4}}
UNIT_CATEGORIES["time"] = {"base": "second", "factors": {
    "ms": 0.001, "second": 1.0, "minute": 60.0, "hour": 3600.0, "day": 86400.0, "week": 604800.0,
    "month": 2629800.0, "year": 31557600.0}}      # month = 30.4375 days, year = 365.25 days

# Nicer names in the answer ("6.21 miles", "5.5 feet")
_PLURAL = {"mile": "miles", "foot": "feet", "inch": "inches", "yard": "yards", "gallon": "gallons",
           "quart": "quarts", "pint": "pints", "cup": "cups", "knot": "knots", "acre": "acres",
           "hectare": "hectares", "tonne": "tonnes", "second": "seconds", "minute": "minutes",
           "hour": "hours", "day": "days", "week": "weeks", "month": "months", "year": "years",
           "byte": "bytes", "bit": "bits", "tbsp": "tbsp", "tsp": "tsp"}


def _display_unit(unit: str, value: float) -> str:
    return _PLURAL.get(unit, unit) if abs(value - 1.0) > 1e-9 else unit

# Temperature mapping helper
TEMP_MAPPINGS = {
    "c": "c", "celsius": "c", "centigrade": "c", "°c": "c",
    "f": "f", "fahrenheit": "f", "°f": "f",
    "k": "k", "kelvin": "k", "°k": "k"
}

# Offline static dictionary for translations of common daily phrases/greetings
OFFLINE_TRANSLATIONS = {
    "es": {
        "hello": "hola", "hi": "hola", "good morning": "buenos días", "good afternoon": "buenas tardes",
        "good night": "buenas noches", "thank you": "gracias", "thanks": "gracias",
        "welcome": "bienvenido", "please": "por favor", "yes": "sí", "no": "no",
        "goodbye": "adiós", "bye": "adiós", "how are you": "¿cómo estás?", "sorry": "lo siento"
    },
    "fr": {
        "hello": "bonjour", "hi": "salut", "good morning": "bonjour", "good afternoon": "bon après-midi",
        "good night": "bonne nuit", "thank you": "merci", "thanks": "merci",
        "welcome": "bienvenue", "please": "s'il vous plaît", "yes": "oui", "no": "non",
        "goodbye": "au revoir", "bye": "salut", "how are you": "comment ça va?", "sorry": "désolé"
    },
    "de": {
        "hello": "hallo", "hi": "hallo", "good morning": "guten morgen", "good afternoon": "guten tag",
        "good night": "gute nacht", "thank you": "danke", "thanks": "danke",
        "welcome": "willkommen", "please": "bitte", "yes": "ja", "no": "nein",
        "goodbye": "auf wiedersehen", "bye": "tschüss", "how are you": "wie geht es dir?", "sorry": "entschuldigung"
    },
    "it": {
        "hello": "ciao", "hi": "ciao", "good morning": "buongiorno", "good afternoon": "buon pomeriggio",
        "good night": "buonanotte", "thank you": "grazie", "thanks": "grazie",
        "welcome": "benvenuto", "please": "per favore", "yes": "sì", "no": "no",
        "goodbye": "arrivederci", "bye": "ciao", "how are you": "come stai?", "sorry": "scusa"
    },
    "pt": {
        "hello": "olá", "hi": "oi", "good morning": "bom dia", "good afternoon": "boa tarde",
        "good night": "boa noite", "thank you": "obrigado", "thanks": "obrigado",
        "welcome": "bem-vindo", "please": "por favor", "yes": "sim", "no": "não",
        "goodbye": "adeus", "bye": "tchau", "how are you": "como vai?", "sorry": "desculpe"
    },
    "ja": {
        "hello": "こんにちは", "hi": "やあ", "good morning": "おはようございます", "good afternoon": "こんにちは",
        "good night": "おやすみなさい", "thank you": "ありがとう", "thanks": "どうも",
        "welcome": "ようこそ", "please": "おねがいします", "yes": "はい", "no": "いいえ",
        "goodbye": "さようなら", "bye": "じゃあね", "how are you": "お元気ですか？", "sorry": "ごめんなさい"
    },
    "zh": {
        "hello": "你好", "hi": "你好", "good morning": "早上好", "good afternoon": "下午好",
        "good night": "晚安", "thank you": "谢谢", "thanks": "谢谢",
        "welcome": "欢迎", "please": "请", "yes": "是", "no": "不",
        "goodbye": "再见", "bye": "拜拜", "how are you": "你好吗？", "sorry": "对不起"
    },
    "hi": {
        "hello": "नमस्ते", "hi": "नमस्ते", "good morning": "सुप्रभात", "good afternoon": "नमस्कार",
        "good night": "शुभ रात्रि", "thank you": "धन्यवाद", "thanks": "शुक्रिया",
        "welcome": "स्वागत", "please": "कृपया", "yes": "हाँ", "no": "नहीं",
        "goodbye": "अलविदा", "bye": "बाय", "how are you": "आप कैसे हैं?", "sorry": "माफ़ कीजिये"
    },
    "en": {
        "hello": "hello", "hi": "hello", "good morning": "good morning", "good afternoon": "good afternoon",
        "good night": "good night", "thank you": "thank you", "thanks": "thanks",
        "welcome": "welcome", "please": "please", "yes": "yes", "no": "no",
        "goodbye": "goodbye", "bye": "bye", "how are you": "how are you?", "sorry": "sorry"
    },
    "ta": {
        "hello": "வணக்கம்", "hi": "வணக்கம்", "good morning": "காலை வணக்கம்", "good afternoon": "மதிய வணக்கம்",
        "good night": "இனிய இரவு", "thank you": "நன்றி", "thanks": "நன்றி",
        "welcome": "வரவேற்பு", "please": "தயவுசெய்து", "yes": "ஆம்", "no": "இல்லை",
        "goodbye": "சென்று வருகிறேன்", "bye": "டாடா", "how are you": "எப்படி இருக்கிறீர்கள்?", "sorry": "மன்னிக்கவும்"
    }
}

LANGUAGE_CODES = {
    "spanish": "es", "spain": "es", "es": "es",
    "french": "fr", "france": "fr", "fr": "fr",
    "german": "de", "germany": "de", "de": "de",
    "italian": "it", "italy": "it", "it": "it",
    "portuguese": "pt", "portugal": "pt", "pt": "pt",
    "japanese": "ja", "japan": "ja", "ja": "ja",
    "chinese": "zh", "china": "zh", "zh": "zh",
    "hindi": "hi", "india": "hi", "hi": "hi",
    "english": "en", "uk": "en", "us": "en", "en": "en",
    "tamil": "ta", "ta": "ta",
    "korean": "ko", "arabic": "ar", "russian": "ru", "bengali": "bn", "bangla": "bn", "urdu": "ur",
    "telugu": "te", "marathi": "mr", "gujarati": "gu", "punjabi": "pa", "malayalam": "ml", "kannada": "kn",
    "turkish": "tr", "dutch": "nl", "thai": "th", "vietnamese": "vi", "indonesian": "id", "swedish": "sv",
    "greek": "el", "polish": "pl", "hebrew": "he", "nepali": "ne", "filipino": "tl", "tagalog": "tl",
    "ukrainian": "uk-ua", "romanian": "ro", "czech": "cs", "hungarian": "hu", "finnish": "fi", "norwegian": "no",
    "danish": "da", "swahili": "sw", "persian": "fa", "farsi": "fa", "malay": "ms"
}

TRANSLITERATION_MAP = {
    "ta": {
        "vanakkam": "hello",
        "nandri": "thank you",
        "nanri": "thank you",
        "varaveerpu": "welcome",
        "thayavuseithu": "please",
        "aam": "yes",
        "illai": "no",
        "eppadi irukkireergal": "how are you",
        "eppadi irukinga": "how are you",
        "mannikkavum": "sorry"
    },
    "hi": {
        "namaste": "hello",
        "dhanyavad": "thank you",
        "shukriya": "thanks",
        "swagat": "welcome",
        "kripya": "please",
        "haan": "yes",
        "nahi": "no",
        "aap kaise hain": "how are you",
        "maaf kijiye": "sorry"
    },
    "ja": {
        "konnichiwa": "hello",
        "arigatou": "thank you",
        "arigato": "thank you",
        "yookoso": "welcome",
        "onegaishimasu": "please",
        "hai": "yes",
        "iie": "no"
    },
    "zh": {
        "nihao": "hello",
        "xiexie": "thank you"
    }
}


def evaluate_conversion(query: str):
    """
    Evaluates unit, timezone, currency, and base conversions.
    Returns (success, result_string)
    """
    q = query.lower().strip()
    q = re.sub(r'[?=\s]+$', '', q) # Strip trailing question marks/equals

    # Intercept bare keywords for interactive conversion pane
    if q == "distance":
        return True, "Open Conversion: length"
    if q in ("timezone", "tz", "time", "timezone conversion", "time conversion"):
        return True, "Open Conversion: timezone"
    if q in ("number system", "number conversion", "number system conversion", "base conversion", "base", "number base"):
        return True, "Open Conversion: number system"
    if q in ("length", "area", "volume", "weight", "mass", "mass/weight", "speed", "pressure", "power", "temperature", "temp", "currency"):
        if q == "currency":
            ensure_rates_loaded()
        return True, f"Open Conversion: {q}"

    # Understand everyday phrasing ("15 euro in rupees", "how many cm in an inch", "5 lakh inr to usd")
    q = normalize_conversion(q)

    # 1. Base / Number System conversions (e.g. "hex ff to binary")
    base_match = re.match(
        r'^(decimal|dec|hex|hexadecimal|bin|binary|oct|octal|base\s*\d+)\s+([+-]?[0-9a-zA-Z]+)\s+(?:to|in)\s+(decimal|dec|hex|hexadecimal|bin|binary|oct|octal|base\s*\d+)$',
        q
    )
    if base_match:
        src_base_str, val_str, dest_base_str = base_match.groups()
        
        # Helper to parse base value
        def get_base_int(b_str):
            b_str = b_str.replace("hexadecimal", "hex").replace("binary", "bin")
            if b_str in ["dec", "decimal"]: return 10
            if b_str == "hex": return 16
            if b_str == "bin": return 2
            if b_str in ["oct", "octal"]: return 8
            m = re.match(r'base\s*(\d+)', b_str)
            if m: return int(m.group(1))
            return None

        src_base = get_base_int(src_base_str)
        dest_base = get_base_int(dest_base_str)
        
        if src_base is not None and dest_base is not None:
            # Validate source and destination base range 2..36
            if not (2 <= src_base <= 36):
                return True, f"Error: Source base must be between 2 and 36 (got {src_base})"
            if not (2 <= dest_base <= 36):
                return True, f"Error: Destination base must be between 2 and 36 (got {dest_base})"
                
            try:
                # Convert source string to integer
                val_int = int(val_str, src_base)
                is_negative = val_int < 0
                abs_val = abs(val_int)
                
                # Format output base
                if dest_base == 10:
                    res = str(val_int)
                elif dest_base == 16:
                    res = hex(val_int)
                elif dest_base == 2:
                    res = bin(val_int)
                elif dest_base == 8:
                    res = oct(val_int)
                else:
                    # Generic base conversion formatting (base 2 to 36)
                    chars = "0123456789abcdefghijklmnopqrstuvwxyz"
                    temp = abs_val
                    digits = []
                    while temp > 0:
                        digits.append(chars[temp % dest_base])
                        temp //= dest_base
                    core = "".join(reversed(digits)) if digits else "0"
                    res = f"-{core}" if is_negative else core
                
                return True, f"{res} ({dest_base_str})"
            except ValueError:
                return True, "Error: Invalid number for source base"
            except Exception as e:
                return True, f"Error: Base conversion failed ({e})"

    # 2. Currency conversion (e.g. "100 usd to eur")
    curr_match = re.match(r'^(\d+(?:\.\d+)?)\s*([a-zA-Z]{3})\s+(?:to|in)\s+([a-zA-Z]{3})$', q)
    if curr_match:
        val_str, src_curr, dest_curr = curr_match.groups()
        src_curr, dest_curr = src_curr.upper(), dest_curr.upper()
        
        # Check if either currency is a recognized currency code
        if src_curr in CURRENCY_RATES or dest_curr in CURRENCY_RATES:
            for code in (src_curr, dest_curr):
                if code not in CURRENCY_RATES:
                    return True, f"Error: Unknown currency '{code}'"
            ensure_rates_loaded()
            src_rate = CURRENCY_RATES.get(src_curr)
            dest_rate = CURRENCY_RATES.get(dest_curr)
            
            # Guard against rate 0/None/missing
            if not src_rate or not dest_rate or src_rate <= 0 or dest_rate <= 0:
                return True, f"Error: Exchange rate unavailable for {src_curr} to {dest_curr}"
                
            try:
                val = float(val_str)
                # Conversion relative to USD base
                usd_val = val / src_rate
                converted = usd_val * dest_rate
                rate = dest_rate / src_rate
                rate_str = f"{rate:.4f}" if rate >= 0.01 else f"{rate:.6g}"
                return True, f"{converted:,.2f} {dest_curr} (1 {src_curr} = {rate_str} {dest_curr}){rates_age_note()}"
            except (ZeroDivisionError, ValueError):
                return True, f"Error: Exchange rate unavailable for {src_curr} to {dest_curr}"

    # 3. Timezone conversion (e.g. "10:30 am est to ist" or "4 pm pst to gmt" or "14 cet in gmt")
    tz_match = re.match(
        r'^(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s+([a-zA-Z]{2,4})\s+(?:to|in)\s+([a-zA-Z]{2,4})$',
        q
    )
    if tz_match:
        hr_str, min_str, ampm, src_tz, dest_tz = tz_match.groups()
        src_tz, dest_tz = src_tz.upper(), dest_tz.upper()
        
        src_offset = get_tz_offset(src_tz)
        dest_offset = get_tz_offset(dest_tz)
        
        if src_offset is not None and dest_offset is not None:
            hr = int(hr_str)
            mn = int(min_str) if min_str is not None else 0
            
            # Validate input time values
            if ampm:
                if hr < 1 or hr > 12 or mn < 0 or mn > 59:
                    return True, "Error: Invalid time format"
            else:
                if hr < 0 or hr > 23 or mn < 0 or mn > 59:
                    return True, "Error: Invalid time format"
            
            # Convert to 24hr format
            if ampm:
                ampm = ampm.lower()
                if ampm == "pm" and hr < 12: hr += 12
                elif ampm == "am" and hr == 12: hr = 0
            
            # Minutes since UTC midnight for source
            total_mins = hr * 60 + mn
            # Subtract source offset to get UTC minutes (using round for fractional offsets)
            utc_mins = total_mins - round(src_offset * 60)
            # Add target offset to get local minutes
            local_mins = utc_mins + round(dest_offset * 60)
            
            # Clamp minutes to 24hr cycle
            local_mins = local_mins % (24 * 60)
            dest_hr = int(local_mins // 60)
            dest_mn = int(local_mins % 60)
            
            # Format output in 12hr or 24hr format matching input
            if ampm:
                out_ampm = "AM"
                if dest_hr >= 12:
                    out_ampm = "PM"
                    if dest_hr > 12: dest_hr -= 12
                elif dest_hr == 0:
                    dest_hr = 12
                return True, f"{dest_hr:02d}:{dest_mn:02d} {out_ampm} {dest_tz}"
            else:
                return True, f"{dest_hr:02d}:{dest_mn:02d} {dest_tz}"

    # 4. Temperature conversions (e.g. "100 f to c", "37 celsius in kelvin")
    temp_match = re.match(
        r'^(\-?\d+(?:\.\d+)?)\s*([a-zA-Z°]+)\s+(?:to|in)\s+([a-zA-Z°]+)$',
        q
    )
    if temp_match:
        val_str, src_unit_str, dest_unit_str = temp_match.groups()
        src_unit = TEMP_MAPPINGS.get(src_unit_str)
        dest_unit = TEMP_MAPPINGS.get(dest_unit_str)
        
        if src_unit and dest_unit:
            val = float(val_str)
            # Standardize to Celsius
            if src_unit == "c": c_val = val
            elif src_unit == "f": c_val = (val - 32.0) * 5.0 / 9.0
            elif src_unit == "k": c_val = val - 273.15

            # Convert to target
            if dest_unit == "c": out_val = c_val
            elif dest_unit == "f": out_val = (c_val * 9.0 / 5.0) + 32.0
            elif dest_unit == "k": out_val = c_val + 273.15
            
            # Pretty symbols
            unit_syms = {"c": "°C", "f": "°F", "k": "K"}
            return True, f"{out_val:.2f} {unit_syms[dest_unit]}"

    # 5. General Unit Conversions (Length, Area, Volume, Weight, Speed, Pressure, Power)
    unit_match = re.match(
        r'^(\d+(?:\.\d+)?)\s*([a-zA-Z0-9\u00b2\u00b3^2^3/\s_]+?)\s+(?:to|in)\s+([a-zA-Z0-9\u00b2\u00b3^2^3/\s_]+?)$',
        q
    )
    if unit_match:
        val_str, src_unit, dest_unit = unit_match.groups()
        val = float(val_str)
        src_unit = src_unit.strip()
        dest_unit = dest_unit.strip()
        
        # "180 cm in feet and inches" -> "5 ft 10.87 in"
        if dest_unit == "ftin" and src_unit in UNIT_CATEGORIES["length"]["factors"]:
            total_in = val * UNIT_CATEGORIES["length"]["factors"][src_unit] / 0.0254
            feet, inches = divmod(round(total_in, 2), 12)
            return True, f"{int(feet)} ft {format_converted_value(inches)} in"

        # Search across all categories
        for category, config in UNIT_CATEGORIES.items():
            factors = config["factors"]
            if src_unit in factors and dest_unit in factors:
                # Convert to base unit, then convert to destination unit
                base_val = val * factors[src_unit]
                converted = base_val / factors[dest_unit]
                
                # Format rounding nicely with significant-digit formatting for small/large values
                res_str = format_converted_value(converted)
                
                return True, f"{res_str} {_display_unit(dest_unit, converted)}"

    # Fallback: if only a value and source unit are given without a target, convert to a default unit per category
    single_match = re.match(r'^(\d+(?:\.\d+)?)\s*([a-zA-Z0-9]+)$', q)
    if single_match:
        val_str, src_unit = single_match.groups()
        val = float(val_str)
        src_unit = src_unit.strip()
        # Define default target units for categories
        default_targets = {
            "length": "km",
            "area": "sq_km",
            "volume": "l",
            "weight": "kg",
            "speed": "km/h",
            "pressure": "bar",
            "power": "kw"
        }
        for category, config in UNIT_CATEGORIES.items():
            factors = config["factors"]
            if src_unit in factors:
                # Choose default target for this category if available
                dest_unit = default_targets.get(category)
                if dest_unit and dest_unit in factors:
                    base_val = val * factors[src_unit]
                    converted = base_val / factors[dest_unit]
                    res_str = format_converted_value(converted)
                    return True, f"{res_str} {dest_unit}"
                # If no default target, just return value in base unit
                base_val = val * factors[src_unit]
                base_unit = config["base"]
                res_str = format_converted_value(base_val)
                return True, f"{res_str} {base_unit}"
        # If unit not recognized, fall through to false
        return False, None
    return False, None

def evaluate_translation(query: str, execute: bool = False):
    """
    Evaluates offline-first translations by dynamically identifying target and source languages in the query.
    When execute is False, online fallback returns a preview without touching the network.
    Returns (success, result_string)
    """
    if not isinstance(query, str) or not query.strip():
        return False, None

    q = query.lower().strip()
    q = re.sub(r'[?=\s]+$', '', q) # Strip trailing question marks/equals
    
    # Intercept bare translation query words to trigger translation panel
    if q in ("translate", "translation", "translate language", "translation pane"):
        return True, "Open Translation: translation"
    
    # Only treat the query as a translation when it is phrased like one ("hello in spanish",
    # "how do you say thank you in french"); a language word elsewhere ("open spanish notes") is not.
    req = parse_translation_request(q, [k for k in LANGUAGE_CODES if len(k) > 2 or k in ("es", "fr", "de", "pt", "ja", "zh", "hi", "en", "ta", "it")])
    if req is None:
        return False, None
    _phrase, _src, _dst = req
    q = f"translate {_phrase} from {_src} to {_dst}" if _src else f"translate {_phrase} to {_dst}"

    # Supported languages
    full_languages = [k for k in LANGUAGE_CODES if len(k) > 2 and k not in ("spain", "france", "germany", "italy", "portugal", "japan", "china", "india", "uk", "us")]
    short_codes = ["es", "fr", "de", "pt", "ja", "zh", "hi", "en", "ta"]   # "it" handled specially below
    
    # 1. Find all language tokens in the query
    found_langs = [] # list of (start_index, end_index, lang_name, lang_code)
    
    # Check full names
    for lang in full_languages:
        for match in re.finditer(r'\b' + lang + r'\b', q):
            found_langs.append((match.start(), match.end(), lang, LANGUAGE_CODES[lang]))
            
    # Check short codes (if not already covered by full names, and avoiding lone "it" unless preceded by to/in)
    for code in list(short_codes) + ["it"]:
        for match in re.finditer(r'\b' + code + r'\b', q):
            # Check if this range overlaps with any already found
            overlap = False
            for start, end, _, _ in found_langs:
                if match.start() >= start and match.end() <= end:
                    overlap = True
                    break
            if overlap:
                continue
                
            # For "it", only accept if preceded by "to" or "in" to avoid English pronoun "it"
            if code == "it":
                before = q[:match.start()].strip()
                if not (before.endswith(" to") or before.endswith(" in")):
                    continue
                    
            found_langs.append((match.start(), match.end(), code, LANGUAGE_CODES[code]))
            
    # Sort found languages by their position in the query
    found_langs.sort(key=lambda x: x[0])
    
    target_lang = None
    target_code = None
    source_code = None
    
    # 2. Assign source and target based on syntax
    if len(found_langs) >= 2:
        # First is source, second is target
        source_code = found_langs[0][3]
        target_code = found_langs[1][3]
        target_lang = found_langs[1][2]
    elif len(found_langs) == 1:
        # Only one language specified, treat it as target
        target_lang = found_langs[0][2]
        target_code = found_langs[0][3]
        
        # Source defaults to English, unless target is English
        if target_code == "en":
            source_code = "es" # default fallback
        else:
            source_code = "en"
            
    if not target_code:
        return False, None
        
    # 3. Extract the phrase to translate by removing all matched language words/codes and connectors
    phrase = q
    for start, end, _, _ in sorted(found_langs, key=lambda x: x[0], reverse=True):
        phrase = phrase[:start] + " " + phrase[end:]
        
    # Clean common prefixes and suffixes
    phrase = re.sub(r'\b(?:translate|translation of|how to say|what is|say|from|to|in|of)\b', ' ', phrase)
    phrase = re.sub(r'\s+', ' ', phrase).strip()
    phrase = phrase.strip().strip("'\"")
    
    if not phrase:
        return False, None
        
    # 4. If target is English and source was not explicitly provided, detect source using script/transliteration
    if target_code == "en" and len(found_langs) < 2:
        # Check non-Latin character scripts first
        if any(0x0B80 <= ord(c) <= 0x0BFF for c in phrase):
            source_code = "ta"
        elif any(0x0900 <= ord(c) <= 0x097F for c in phrase):
            source_code = "hi"
        elif any(0x3040 <= ord(c) <= 0x30FF or 0x4E00 <= ord(c) <= 0x9FFF for c in phrase):
            # Japanese/Chinese characters
            source_code = "ja" if any(0x3040 <= ord(c) <= 0x30FF for c in phrase) else "zh"
        else:
            # Check transliteration map
            clean_phrase = re.sub(r'[^a-z0-9]', '', phrase.lower())
            found_src = None
            for code, trans_dict in TRANSLITERATION_MAP.items():
                if clean_phrase in trans_dict:
                    found_src = code
                    break
            if found_src:
                source_code = found_src

    # 5. Check offline dictionaries
    # Translating from English to target
    if source_code == "en" and target_code in OFFLINE_TRANSLATIONS:
        dict_lang = OFFLINE_TRANSLATIONS[target_code]
        if phrase in dict_lang:
            return True, f"{dict_lang[phrase].capitalize()} ({target_code.upper()})"
            
    # Translating from source to English (native script matching)
    if target_code == "en" and source_code in OFFLINE_TRANSLATIONS:
        dict_lang = OFFLINE_TRANSLATIONS[source_code]
        for eng_word, target_word in dict_lang.items():
            if phrase == target_word or phrase == eng_word:
                return True, f"{eng_word.capitalize()} ({target_code.upper()})"
                
    # Translating from transliterated source to English (transliteration matching)
    if target_code == "en" and source_code in TRANSLITERATION_MAP:
        trans_dict = TRANSLITERATION_MAP[source_code]
        clean_phrase = re.sub(r'[^a-z0-9]', '', phrase.lower())
        if clean_phrase in trans_dict:
            eng_word = trans_dict[clean_phrase]
            return True, f"{eng_word.capitalize()} ({target_code.upper()})"

    # 6. Secondary fallback: run MyMemory API call
    if source_code == target_code:
        return True, f"{phrase} ({target_code.upper()})"

    if not execute:
        return True, f"Press Enter to translate '{phrase}' to {target_code.upper()}"

    try:
        url_phrase = urllib.parse.quote(phrase)
        url = f"https://api.mymemory.translated.net/get?q={url_phrase}&langpair={source_code}|{target_code}"
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=3) as response:
            data = json.loads(response.read().decode())
            translated_text = data.get("responseData", {}).get("translatedText")
            if translated_text:
                if "IS AN INVALID" in translated_text.upper() or "INVALID LANGUAGE" in translated_text.upper():
                    return True, f"Error: Invalid language pair {source_code.upper()} to {target_code.upper()}"
                return True, f"{translated_text} ({target_code.upper()})"
        logger.warning(f"Translation API returned empty text for '{phrase}' ({source_code}->{target_code})")
        return True, f"Error: Could not find a translation for '{phrase}'."
    except urllib.error.URLError as e:
        logger.warning(f"Translation network error for '{phrase}' ({source_code}->{target_code}): {e}")
        if isinstance(getattr(e, "reason", None), TimeoutError):
            return True, f"Error: Translation timed out for '{phrase}'. Please try again."
        return True, "Error: Translation service is unavailable. Please check your internet connection."
    except TimeoutError as e:
        logger.warning(f"Translation request timed out for '{phrase}' ({source_code}->{target_code}): {e}")
        return True, f"Error: Translation timed out for '{phrase}'. Please try again."
    except Exception as e:
        logger.warning(f"Translation failed for '{phrase}' ({source_code}->{target_code}): {e}")
        return True, f"Error: Could not translate '{phrase}' right now. Please try again later."
