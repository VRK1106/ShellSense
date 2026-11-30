"""Human phrasing -> canonical query.

People say "15 euro to inr", "how much is 15 euros in indian rupees?", "€15 in rs", "5 lakh inr to usd".
This module turns such phrasings into the canonical forms the evaluators already understand
("15 eur to inr", "10 mph to km/h", "10:30 am est to ist", "dec 255 to hex", "(80 * 15 / 100)").
Pure string functions: no I/O, no side effects, safe to run on every keystroke.
"""
import re

# ---------------------------------------------------------------- number words
_ONES = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50, "sixty": 60,
         "seventy": 70, "eighty": 80, "ninety": 90}
_SCALES = {"thousand": 10**3, "lakh": 10**5, "lakhs": 10**5, "lac": 10**5, "lacs": 10**5,
           "crore": 10**7, "crores": 10**7, "million": 10**6, "billion": 10**9}
_NUM_WORDS = set(_ONES) | set(_TENS) | set(_SCALES) | {"hundred"}

# "5 lakh", "2 million", "1.5k" (k only when glued to the number: "300 k" stays Kelvin)
_MULT_WORDS = {"thousand": 1e3, "grand": 1e3, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5,
               "crore": 1e7, "crores": 1e7, "cr": 1e7, "million": 1e6, "billion": 1e9, "bn": 1e9}


def _fmt_num(x: float) -> str:
    if float(x).is_integer():
        return str(int(x))
    return repr(float(x))


def words_to_numbers(q: str) -> str:
    """'fifteen euro' -> '15 euro', 'a hundred dollars' -> '100 dollars', 'two thousand' -> '2000'."""
    q = re.sub(r"\b(?:a|an)\s+(?=hundred|thousand|lakh|lac|crore|million|billion)", "one ", q)
    tokens = q.split()
    out, i = [], 0
    while i < len(tokens):
        if tokens[i] in _NUM_WORDS:
            total = current = 0
            j = i
            while j < len(tokens):
                w = tokens[j]
                if w == "and" and j + 1 < len(tokens) and tokens[j + 1] in _NUM_WORDS and j > i:
                    j += 1
                    continue
                if w in _ONES:
                    current += _ONES[w]
                elif w in _TENS:
                    current += _TENS[w]
                elif w == "hundred":
                    current = (current or 1) * 100
                elif w in _SCALES:
                    total += (current or 1) * _SCALES[w]
                    current = 0
                else:
                    break
                j += 1
            out.append(str(total + current))
            i = j
        else:
            out.append(tokens[i])
            i += 1
    return " ".join(out)


def apply_multipliers(q: str) -> str:
    """'5 lakh' -> '500000', '1.5k' -> '1500', '2 million' -> '2000000'."""
    def mult_word(m):
        return _fmt_num(float(m.group(1)) * _MULT_WORDS[m.group(2)])
    q = re.sub(r"(\d+(?:\.\d+)?)\s*(thousand|grand|lakhs?|lacs?|crores?|cr|million|billion|bn)\b", mult_word, q)
    # not when it is Kelvin ("300k to c")
    q = re.sub(r"(\d+(?:\.\d+)?)k\b(?!\w)(?!\s*(?:to|in)\s+(?:°|deg(?:rees?)?\s*)?(?:c|f|celsius|fahrenheit)\b)",
               lambda m: _fmt_num(float(m.group(1)) * 1e3), q)
    return q


# ------------------------------------------------------------------- filler
_PREFIX = re.compile(
    r"^(?:hey\s+|ok\s+|okay\s+|please\s+|pls\s+|kindly\s+|can you\s+|could you\s+|would you\s+|"
    r"tell me\s+|show me\s+|give me\s+|let me know\s+|i want to know\s+|i need to know\s+|i want\s+|i need\s+|"
    r"convert\s+|change\s+|turn\s+|transform\s+|calculate\s+|calc\s+|compute\s+|solve\s+|work out\s+|"
    r"find\s+|get\s+|check\s+|what is\s+|what's\s+|whats\s+|what are\s+|what will be\s+|what would be\s+|"
    r"how much is\s+|how much are\s+|how much does\s+|how much would\s+|how much\s+|the value of\s+|value of\s+|"
    r"price of\s+|rate of\s+|exchange rate (?:from|between|of)\s+|exchange rate\s+|the rate of\s+|"
    r"rate from\s+|from\s+|between\s+|the\s+)+")
_SUFFIX = re.compile(
    r"(?:\s+(?:please|pls|thanks|thank you|now|today|right now|exactly|approx|approximately|rate|price|value|"
    r"worth|equivalent|equals?|is)|[\s?!.=]+)+$")
_LEAD_WORDS_BEFORE_NUMBER = re.compile(r"^(?:[a-z']+\s+){1,5}(?=[-+]?\d)")


def strip_filler(q: str) -> str:
    q = q.strip()
    prev = None
    while prev != q:
        prev = q
        q = _PREFIX.sub("", q).strip()
        q = _SUFFIX.sub("", q).strip()
    return q


# ------------------------------------------------------------------ currency
CURRENCY_ALIASES = {
    "USD": ["usd", "us dollar", "us dollars", "american dollar", "american dollars", "dollar", "dollars",
            "buck", "bucks", "greenback", "$", "united states dollar", "united states dollars"],
    "EUR": ["eur", "euro", "euros", "eu euro", "european euro", "€"],
    "GBP": ["gbp", "pound", "pounds", "pound sterling", "pounds sterling", "sterling", "quid", "uk pound",
            "uk pounds", "british pound", "british pounds", "£", "gb pound"],
    "INR": ["inr", "rupee", "rupees", "rs", "rs.", "indian rupee", "indian rupees", "inr rupees", "₹", "rupaye"],
    "JPY": ["jpy", "yen", "japanese yen", "¥"],
    "CNY": ["cny", "yuan", "rmb", "renminbi", "chinese yuan", "chinese renminbi", "cn yuan"],
    "CAD": ["cad", "canadian dollar", "canadian dollars", "cad dollar", "loonie"],
    "AUD": ["aud", "australian dollar", "australian dollars", "aussie dollar", "aussie dollars"],
    "NZD": ["nzd", "new zealand dollar", "new zealand dollars", "kiwi dollar", "kiwi dollars", "nz dollar", "nz dollars"],
    "SGD": ["sgd", "singapore dollar", "singapore dollars", "sing dollar", "sing dollars"],
    "HKD": ["hkd", "hong kong dollar", "hong kong dollars", "hk dollar", "hk dollars"],
    "CHF": ["chf", "swiss franc", "swiss francs", "franc", "francs"],
    "AED": ["aed", "dirham", "dirhams", "uae dirham", "uae dirhams", "emirati dirham", "emirati dirhams"],
    "SAR": ["sar", "saudi riyal", "saudi riyals", "riyal", "riyals", "saudi rial"],
    "QAR": ["qar", "qatari riyal", "qatari riyals", "qatar riyal"],
    "KWD": ["kwd", "kuwaiti dinar", "kuwaiti dinars", "kuwait dinar", "dinar", "dinars"],
    "BHD": ["bhd", "bahraini dinar", "bahraini dinars"],
    "OMR": ["omr", "omani rial", "omani rials", "omani riyal"],
    "KRW": ["krw", "won", "korean won", "south korean won", "₩"],
    "MXN": ["mxn", "mexican peso", "mexican pesos", "peso", "pesos"],
    "BRL": ["brl", "real", "reais", "brazilian real", "brazilian reais"],
    "ZAR": ["zar", "rand", "south african rand"],
    "RUB": ["rub", "ruble", "rubles", "rouble", "roubles", "russian ruble", "russian rubles"],
    "TRY": ["try", "lira", "turkish lira", "liras"],
    "THB": ["thb", "baht", "thai baht"],
    "MYR": ["myr", "ringgit", "malaysian ringgit"],
    "IDR": ["idr", "rupiah", "indonesian rupiah"],
    "PKR": ["pkr", "pakistani rupee", "pakistani rupees"],
    "BDT": ["bdt", "taka", "bangladeshi taka"],
    "LKR": ["lkr", "sri lankan rupee", "sri lankan rupees"],
    "NPR": ["npr", "nepali rupee", "nepali rupees", "nepalese rupee", "nepalese rupees"],
    "SEK": ["sek", "swedish krona", "swedish kronor", "krona", "kronor"],
    "NOK": ["nok", "norwegian krone", "norwegian kroner", "krone", "kroner"],
    "DKK": ["dkk", "danish krone", "danish kroner"],
    "PLN": ["pln", "zloty", "polish zloty", "zlotys"],
    "ILS": ["ils", "shekel", "shekels", "israeli shekel", "israeli shekels"],
    "PHP": ["php", "philippine peso", "philippine pesos", "filipino peso"],
    "VND": ["vnd", "dong", "vietnamese dong"],
    "EGP": ["egp", "egyptian pound", "egyptian pounds"],
}
_CURRENCY_LOOKUP = {}
for _code, _names in CURRENCY_ALIASES.items():
    for _n in _names:
        _CURRENCY_LOOKUP[_n] = _code
_SYMBOL_CODES = {"₹": "inr", "€": "eur", "£": "gbp", "¥": "jpy", "$": "usd", "₩": "krw"}


def currency_code(phrase: str):
    p = phrase.strip().lower()
    p = re.sub(r"^(?:the|some|a|an)\s+", "", p)
    return _CURRENCY_LOOKUP.get(p)


# ---------------------------------------------------------------------- units
# canonical unit key (must exist in UNIT_CATEGORIES factors) -> spellings people use
_UNIT_SPELLINGS = {
    # length
    "m": ["m", "meter", "meters", "metre", "metres", "mt", "mtr", "mtrs"],
    "km": ["km", "kms", "kilometer", "kilometers", "kilometre", "kilometres", "kilo meter", "kilo meters"],
    "cm": ["cm", "cms", "centimeter", "centimeters", "centimetre", "centimetres"],
    "mm": ["mm", "mms", "millimeter", "millimeters", "millimetre", "millimetres"],
    "mile": ["mile", "miles", "mi", "mis"],
    "yard": ["yard", "yards", "yd", "yds"],
    "foot": ["foot", "feet", "ft", "fts", "ft."],
    "inch": ["inch", "inches", "in.", "inchs"],
    "nmi": ["nmi", "nautical mile", "nautical miles"],
    "ftin": ["ft and inches", "feet and inches", "ft and inch", "feet and inch", "ft & inches", "feet & inches",
              "ft in", "feet inches", "ft inches", "feet and in", "ft and in", "feet inch"],
    # weight
    "g": ["g", "gm", "gms", "gr", "gram", "grams", "gramme", "grammes"],
    "kg": ["kg", "kgs", "kilo", "kilos", "kilogram", "kilograms", "kilogramme", "kilogrammes", "kgm"],
    "mg": ["mg", "mgs", "milligram", "milligrams"],
    "lb": ["lb", "lbs", "pound", "pounds", "lb."],
    "oz": ["oz", "ounce", "ounces", "oz."],
    "tonne": ["tonne", "tonnes", "metric ton", "metric tons", "mt."],
    "ton": ["ton", "tons", "us ton", "short ton"],
    "quintal": ["quintal", "quintals", "qtl"],
    "stone": ["stone", "stones", "st"],
    # volume
    "l": ["l", "lt", "ltr", "ltrs", "lit", "liter", "liters", "litre", "litres"],
    "ml": ["ml", "mls", "milliliter", "milliliters", "millilitre", "millilitres", "cc"],
    "gallon": ["gal", "gals", "gallon", "gallons", "us gallon", "us gallons"],
    "quart": ["qt", "qts", "quart", "quarts"],
    "pint": ["pt", "pts", "pint", "pints"],
    "cup": ["cup", "cups"],
    "fl oz": ["fl oz", "floz", "fl. oz", "fluid ounce", "fluid ounces", "fl ounce", "fl ounces"],
    "tbsp": ["tbsp", "tbsps", "tablespoon", "tablespoons", "tbs", "tbl"],
    "tsp": ["tsp", "tsps", "teaspoon", "teaspoons"],
    # speed
    "km/h": ["km/h", "kmh", "kmph", "kph", "km/hr", "kms/hr", "kilometer per hour", "kilometers per hour",
             "kilometre per hour", "kilometres per hour", "kilometers an hour", "km per hour", "kms per hour"],
    "mph": ["mph", "mi/h", "mi/hr", "miles per hour", "mile per hour", "miles an hour", "miles/hour", "mile/hr"],
    "m/s": ["m/s", "mps", "meter per second", "meters per second", "metre per second", "metres per second",
            "m per sec"],
    "knot": ["knot", "knots", "kt", "kts"],
    # area
    "sq ft": ["sq ft", "sqft", "sq. ft", "sq.ft", "sq feet", "sq foot", "square foot", "square feet", "ft2", "ft^2",
              "ft²", "sft"],
    "sq m": ["sq m", "sqm", "sq. m", "sq.m", "sq meter", "sq meters", "sq metre", "sq metres", "square meter",
             "square meters", "square metre", "square metres", "m2", "m^2", "m²", "sq mt", "sqmt"],
    "sq km": ["sq km", "sqkm", "sq. km", "square kilometer", "square kilometers", "square kilometre",
              "square kilometres", "km2", "km^2", "km²"],
    "sq yard": ["sq yard", "sq yards", "sqyd", "sq yd", "square yard", "square yards", "yd2", "gaj"],
    "sq mile": ["sq mile", "sq miles", "sqmi", "square mile", "square miles", "mi2"],
    "acre": ["acre", "acres"],
    "hectare": ["hectare", "hectares", "ha"],
    "cent": ["cent", "cents"],
    "guntha": ["guntha", "gunthas", "gunta"],
    # pressure / power / energy
    "pa": ["pa", "pascal", "pascals"],
    "kpa": ["kpa", "kilopascal", "kilopascals"],
    "bar": ["bar", "bars"],
    "psi": ["psi", "pounds per square inch", "pound per square inch"],
    "atm": ["atm", "atmosphere", "atmospheres"],
    "mmhg": ["mmhg", "mm hg", "torr"],
    "w": ["w", "watt", "watts"],
    "kw": ["kw", "kilowatt", "kilowatts"],
    "hp": ["hp", "bhp", "horsepower", "horse power"],
    "kwh": ["kwh", "kilowatt hour", "kilowatt hours", "unit", "units"],
    "j": ["j", "joule", "joules"],
    "kj": ["kj", "kilojoule", "kilojoules"],
    "cal": ["cal", "calorie", "calories"],
    "kcal": ["kcal", "kilocalorie", "kilocalories", "kcals"],
    # data
    "byte": ["b", "byte", "bytes"],
    "kb": ["kb", "kilobyte", "kilobytes", "kbs"],
    "mb": ["mb", "megabyte", "megabytes", "mbs"],
    "gb": ["gb", "gigabyte", "gigabytes", "gbs", "gig", "gigs"],
    "tb": ["tb", "terabyte", "terabytes", "tbs"],
    "bit": ["bit", "bits"],
    # time
    "ms": ["ms", "msec", "msecs", "millisecond", "milliseconds"],
    "second": ["s", "sec", "secs", "second", "seconds"],
    "minute": ["min", "mins", "minute", "minutes"],
    "hour": ["h", "hr", "hrs", "hour", "hours"],
    "day": ["d", "day", "days"],
    "week": ["wk", "wks", "week", "weeks"],
    "month": ["mo", "mos", "month", "months"],
    "year": ["y", "yr", "yrs", "year", "years"],
}
_UNIT_LOOKUP = {}
for _canon, _names in _UNIT_SPELLINGS.items():
    for _n in _names:
        _UNIT_LOOKUP[_n] = _canon

_TEMP_LOOKUP = {"c": "c", "celsius": "c", "centigrade": "c", "celcius": "c", "celsious": "c",
                "f": "f", "fahrenheit": "f", "farenheit": "f", "fahrenhiet": "f",
                "k": "k", "kelvin": "k"}


def unit_key(phrase: str):
    p = phrase.strip().lower()
    p = re.sub(r"^(?:the|a|an|one)\s+", "", p)
    p = re.sub(r"\s+", " ", p)
    return _UNIT_LOOKUP.get(p)


def temp_key(phrase: str):
    p = re.sub(r"\b(?:degrees?|deg|º|°)\b|[°º]", " ", phrase.strip().lower())
    p = re.sub(r"\s+", " ", p).strip()
    p = re.sub(r"^(?:in|the|of)\s+", "", p)
    return _TEMP_LOOKUP.get(p)


# ------------------------------------------------------------------ time zones
TZ_ALIASES = {
    "ET": ["et", "est", "edt", "eastern", "eastern time", "new york", "newyork", "nyc", "ny", "new york time", "us east",
           "toronto", "miami", "boston", "washington", "washington dc", "atlanta", "us eastern"],
    "CT": ["ct", "cst", "cdt", "central", "central time", "chicago", "dallas", "houston", "mexico city", "us central"],
    "MT": ["mt", "mst", "mdt", "mountain", "mountain time", "denver", "phoenix", "us mountain"],
    "PT": ["pt", "pst", "pdt", "pacific", "pacific time", "los angeles", "la", "california", "san francisco", "sf",
           "seattle", "us west", "silicon valley", "vancouver", "us pacific"],
    "IST": ["ist", "india", "indian", "indian time", "india time", "delhi", "mumbai", "bombay", "bangalore",
            "bengaluru", "chennai", "kolkata", "calcutta", "hyderabad", "pune", "indian standard time"],
    "GMT": ["gmt", "utc", "zulu", "greenwich"],
    "UK": ["uk", "london", "britain", "england", "british", "uk time", "london time", "bst"],
    "CE": ["ce", "cet", "cest", "paris", "berlin", "germany", "france", "europe", "central europe", "madrid", "rome",
           "amsterdam", "italy", "spain", "european", "zurich", "switzerland", "vienna", "stockholm"],
    "EE": ["ee", "eet", "eest", "athens", "helsinki", "kyiv", "kiev", "bucharest"],
    "GST": ["gst", "dubai", "uae", "abu dhabi", "gulf", "emirates"],
    "MSK": ["msk", "moscow", "russia"],
    "PKT": ["pkt", "pakistan", "karachi", "lahore", "islamabad"],
    "BDT": ["bdt", "dhaka", "bangladesh"],
    "SGT": ["sgt", "singapore"],
    "HKT": ["hkt", "hong kong", "hk"],
    "BJT": ["bjt", "china", "beijing", "shanghai", "chinese", "china time"],
    "JST": ["jst", "japan", "tokyo", "japanese", "japan time"],
    "KST": ["kst", "korea", "seoul", "south korea", "korean"],
    "AET": ["aet", "aedt", "aest", "sydney", "melbourne", "australia", "canberra", "australian", "brisbane"],
    "AWST": ["awst", "perth"],
    "NZST": ["nzst", "nzdt", "new zealand", "auckland", "nz"],
    "SAST": ["sast", "south africa", "johannesburg", "cape town"],
    "EAT": ["eat", "nairobi", "kenya"],
    "WAT": ["wat", "lagos", "nigeria"],
    "ICT": ["ict", "bangkok", "thailand", "vietnam", "hanoi"],
    "PHT": ["pht", "manila", "philippines"],
    "WIB": ["wib", "jakarta", "indonesia"],
    "BRT": ["brt", "brazil", "sao paulo", "brasilia"],
}
_TZ_LOOKUP = {}
for _code, _names in TZ_ALIASES.items():
    for _n in _names:
        _TZ_LOOKUP[_n] = _code


_KEEP_ABBR = {"est", "edt", "cst", "cdt", "mst", "mdt", "pst", "pdt", "cet", "cest", "eet", "eest", "bst",
              "jst", "kst", "hkt", "sgt", "pkt", "bdt", "aest", "aedt", "awst", "nzst", "nzdt", "ist", "gmt",
              "sast", "eat", "wat", "msk", "gst", "ict", "pht", "wib", "brt", "bjt"}


def _keep_abbr(phrase: str):
    p = phrase.strip().lower()
    return p.upper() if p in _KEEP_ABBR else ("GMT" if p in ("utc", "zulu") else None)


def tz_code(phrase: str):
    p = phrase.strip().lower()
    p = re.sub(r"\b(?:time|timezone|time zone|standard time)\b", " ", p)
    p = re.sub(r"^(?:the|in|at|for)\s+", "", p)
    p = re.sub(r"\s+", " ", p).strip()
    return _TZ_LOOKUP.get(p)


# ---------------------------------------------------------------- base names
_BASE_WORDS = {"decimal": "dec", "dec": "dec", "hex": "hex", "hexadecimal": "hex", "hexa": "hex",
               "bin": "bin", "binary": "bin", "oct": "oct", "octal": "oct"}
_BASE_NAME_RE = r"(?:decimal|dec|hexadecimal|hexa|hex|binary|bin|octal|oct|base\s*\d+)"


def _base_code(word: str):
    w = word.strip().lower()
    if w in _BASE_WORDS:
        return _BASE_WORDS[w]
    m = re.match(r"^base\s*(\d+)$", w)
    return f"base {m.group(1)}" if m else None


# ------------------------------------------------------------ main normalizers
_CONNECTOR = re.compile(r"\s*(?:=\s*\??|-+>|=>|→|⇒|➜|>)\s*|"
                        r"\s+(?:into|in to|as|equals?|equal to|vs\.?|versus|worth in|worth to|in terms of)\s+")
_NUM = r"-?\d+(?:\.\d+)?"


def _basic_clean(q: str) -> str:
    q = q.lower().strip()
    q = q.replace("’", "'").replace("‘", "'").replace("”", '"').replace("“", '"')
    q = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", q)          # 1,000 -> 1000
    q = re.sub(r"\s+", " ", q)
    return q


def _symbols_to_codes(q: str) -> str:
    # "€15" / "€ 15" -> "15 eur" ; "15€" / "15 €" -> "15 eur"; stand-alone symbol -> code
    for sym, code in _SYMBOL_CODES.items():
        q = re.sub(rf"{re.escape(sym)}\s*({_NUM}(?:k\b)?)", rf"\1 {code}", q)
        q = q.replace(sym, f" {code} ")
    q = re.sub(r"\s+", " ", q).strip()
    return q


def _feet_inches(q: str) -> str:
    q = re.sub(r"(\d+)\s*'\s*(\d+(?:\.\d+)?)(?:\s*(?:\"|''))?",
               lambda m: f"{_fmt_num(int(m.group(1)) * 12 + float(m.group(2)))} inch", q)
    # "5 feet 6 inches", "6 ft 2 in", "5 foot 10"  ->  total inches
    q = re.sub(r"(\d+(?:\.\d+)?)\s*(?:feet|foot|ft)\s*(?:and\s+)?(\d+(?:\.\d+)?)\s*(?:inches|inch|in)?(?=\s|$)",
               lambda m: f"{_fmt_num(float(m.group(1)) * 12 + float(m.group(2)))} inch", q)
    q = re.sub(r"(\d+(?:\.\d+)?)\s*'(?!')", r"\1 feet", q)
    q = re.sub(r"(\d+(?:\.\d+)?)\s*(?:\"|'')", r"\1 inch", q)
    return q


def _how_many(q: str) -> str:
    """'how many cm in an inch' -> '1 inch to cm'; 'how many miles is 10 km' -> '10 km to miles'."""
    m = re.match(rf"^how many (.+?) (?:are |is |would be )?(?:there )?(?:in|make up|equal to|equals) "
                 rf"(?:(?:a|an|one)\s+|({_NUM})\s*)?(.+)$", q)
    if m:
        what, n, frm = m.groups()
        return f"{n or '1'} {frm} to {what}"
    m = re.match(rf"^how many (.+?) (?:is|are) ({_NUM})\s*(.+)$", q)
    if m:
        what, n, frm = m.groups()
        return f"{n} {frm} to {what}"
    return q


def _split_glued_numbers(q: str) -> str:
    """'15eur' -> '15 eur', '100f' -> '100 f', '10kb' -> '10 kb' (only when the letters are a known word)."""
    def fix(m):
        num, word = m.group(1), m.group(2)
        if (currency_code(word) or unit_key(word) or word in _TEMP_LOOKUP or word in ("am", "pm")
                or _base_code(word)):
            return f"{num} {word}"
        return m.group(0)
    return re.sub(rf"(?<![\w.])({_NUM})([a-z]+)\b", fix, q)


def normalize_conversion(query: str) -> str:
    """Canonical form of a conversion query, or the lower-cased query unchanged if none is recognised."""
    original = query.strip().lower()
    q = _basic_clean(query)
    # "I have 200 euros, how much in rupees" -> "200 euros to rupees"
    m = re.match(rf"^(?:i have|i've got|i got|i own|i've|my)\s+({_NUM})\s+(.+?)\s+(?:how much|what|which)"
                 rf"(?:\s+(?:is|will|would)\s+(?:that|it|this)(?:\s+be)?)?\s*(?:in|is in|worth in|to)\s+(.+)$", q)
    if m:
        q = f"{m.group(1)} {m.group(2)} to {m.group(3)}"
    scale = _canon_scale(strip_filler(q))
    if scale:
        return scale
    q = _symbols_to_codes(q)
    q = _feet_inches(q)
    q = re.sub(rf"({_NUM})\s*grand\b", lambda m: _fmt_num(float(m.group(1)) * 1000) + " usd", q)   # "5 grand"
    q = apply_multipliers(q)
    q = words_to_numbers(q)
    q = _how_many(strip_filler(q))
    q = strip_filler(q)
    # "rupees 500 to dollars", "inr 500 to usd", "usd100 to inr": currency written before the amount
    m = re.match(rf"^([a-z. ]+?)\s*({_NUM})\s+(?:to|in)\s+(.+)$", q)
    if m and currency_code(m.group(1)):
        q = f"{m.group(2)} {m.group(1)} to {m.group(3)}"
    # "euro/inr", "usd/inr"
    m = re.match(r"^([a-z. ]+?)\s*/\s*([a-z. ]+)$", q)
    if m and currency_code(m.group(1)) and currency_code(m.group(2)):
        q = f"{m.group(1)} to {m.group(2)}"
    # drop a short lead-in before the number: "my weight is 70 kg in lbs", "how fast is 100 kmh in mph"
    m = _LEAD_WORDS_BEFORE_NUMBER.match(q)
    if m and not re.match(r"^(?:dec|hex|bin|oct|decimal|binary|octal|hexadecimal|base)\b", q):
        q = q[m.end():]
    q = _split_glued_numbers(q)
    q = re.sub(r"(\d)\s*[:.]\s*(\d{2})\s*(am|pm)\b", r"\1:\2 \3", q)      # 10.30 am -> 10:30 am
    q = re.sub(r"\bnoon\b", "12 pm", q)
    q = re.sub(r"\bmidnight\b", "12 am", q)
    q = _CONNECTOR.sub(" to ", q)
    q = re.sub(r"\s+", " ", q).strip()

    canon = (_canon_base(q) or _canon_timezone(q) or _canon_currency(q) or _canon_temperature(q)
             or _canon_unit(q))
    return canon or original


_SCALE_NAMES = {"thousand": "thousand", "lakh": "lakh", "lakhs": "lakh", "lac": "lakh", "lacs": "lakh",
                "crore": "crore", "crores": "crore", "million": "million", "billion": "billion"}


def _canon_scale(q: str):
    """'1 lakh to million' -> '1 lakh to million' (pure number-size conversion, Indian + western)."""
    names = "thousand|lakhs?|lacs?|crores?|million|billion"
    m = re.match(rf"^({_NUM})\s*({names})\s+(?:to|in|into)\s+({names})$", q)
    if m:
        return f"{m.group(1)} {_SCALE_NAMES[m.group(2)]} to {_SCALE_NAMES[m.group(3)]}"
    return None


def _split_pair(q: str):
    """'<value> <src> to <dest>' -> (value|None, src, dest); also '<src> to <dest>' (value None)."""
    m = re.match(rf"^({_NUM})\s*(.+?)\s+(?:to|in)\s+(.+)$", q)
    if m:
        return m.group(1), m.group(2).strip(), m.group(3).strip()
    m = re.match(r"^([a-z$€£¥₹ .'/^²2-]+?)\s+(?:to|in)\s+(.+)$", q)
    if m:
        return None, m.group(1).strip(), m.group(2).strip()
    return None, None, None


def _canon_currency(q: str):
    val, src, dest = _split_pair(q)
    if src is None:
        # "15 eur inr" / "15 euro inr" (no connector) or "eur inr rate"
        m = re.match(rf"^({_NUM})\s*([a-z. ]+?)\s+([a-z. ]+)$", q)
        if m and currency_code(m.group(2)) and currency_code(m.group(3)):
            val, src, dest = m.group(1), m.group(2), m.group(3)
        else:
            m = re.match(r"^([a-z. ]+?)\s+([a-z. ]{2,})$", q)
            if m and currency_code(m.group(1)) and currency_code(m.group(2)):
                val, src, dest = None, m.group(1), m.group(2)
    if src is None:
        return None
    sc, dc = currency_code(src), currency_code(dest)
    if sc and dc:
        return f"{val or '1'} {sc.lower()} to {dc.lower()}"
    # one side is a real currency, the other looks like a 3-letter code we do not know
    if (sc and re.fullmatch(r"[a-z]{3}", dest) and not unit_key(dest)) or \
       (dc and re.fullmatch(r"[a-z]{3}", src) and not unit_key(src)):
        return f"{val or '1'} {src.replace(' ', '')} to {dest.replace(' ', '')}"
    return None


def _canon_temperature(q: str):
    val, src, dest = _split_pair(q)
    if val is None or src is None:
        return None
    s, d = temp_key(src), temp_key(dest)
    if s and d:
        return f"{val} {s} to {d}"
    return None


def _canon_unit(q: str):
    val, src, dest = _split_pair(q)
    if val is None or src is None:
        return None
    s, d = unit_key(src), unit_key(dest)
    if s and d:
        volume = {"l", "ml", "gallon", "quart", "pint", "cup", "tbsp", "tsp", "fl oz"}
        if s == "oz" and d in volume:
            s = "fl oz"                      # "500 ml to oz" means fluid ounces
        elif d == "oz" and s in volume:
            d = "fl oz"
        return f"{val} {s} to {d}"
    return None


def _canon_timezone(q: str):
    m = re.match(r"^(\d{1,2}(?::\d{2})?)\s*(am|pm)?\s+(.+?)\s+(?:to|in)\s+(.+)$", q)
    if not m:
        return None
    clock, ampm, src, dest = m.groups()
    sc, dc = tz_code(src), tz_code(dest)
    if sc and dc:
        sc = _keep_abbr(src) or sc
        dc = _keep_abbr(dest) or dc
        return f"{clock}{(' ' + ampm) if ampm else ''} {sc} to {dc}"
    return None


def _canon_base(q: str):
    # 0xff / 0b1010 / 0o17 prefixes imply the source base
    q2 = re.sub(r"\b0x([0-9a-f]+)\b", r"hex \1", q)
    q2 = re.sub(r"\b0b([01]+)\b", r"bin \1", q2)
    q2 = re.sub(r"\b0o([0-7]+)\b", r"oct \1", q2)
    # "hex ff to decimal" already canonical
    if re.match(rf"^{_BASE_NAME_RE}\s+[+-]?[0-9a-z]+\s+(?:to|in)\s+{_BASE_NAME_RE}$", q2):
        a, v, b = re.match(rf"^({_BASE_NAME_RE})\s+([+-]?[0-9a-z]+)\s+(?:to|in)\s+({_BASE_NAME_RE})$", q2).groups()
        return f"{_base_code(a)} {v} to {_base_code(b)}"
    # "1010 binary to decimal" / "255 decimal to hexadecimal"
    m = re.match(rf"^([+-]?[0-9a-z]+)\s+({_BASE_NAME_RE})\s+(?:to|in)\s+({_BASE_NAME_RE})$", q2)
    if m:
        v, a, b = m.groups()
        return f"{_base_code(a)} {v} to {_base_code(b)}"
    # "255 to hex" / "255 in binary" / "ff to decimal" (source base guessed)
    m = re.match(rf"^([+-]?[0-9a-z]+)\s+(?:to|in)\s+({_BASE_NAME_RE})$", q2)
    if m:
        v, b = m.groups()
        if re.fullmatch(r"[+-]?\d+", v):
            return f"dec {v} to {_base_code(b)}"
        if re.fullmatch(r"[+-]?[0-9a-f]+", v):
            return f"hex {v} to {_base_code(b)}"
    return None


# ----------------------------------------------------------------------- math
_MATH_WORD_TOKENS = (set(_NUM_WORDS) | {
    "plus", "minus", "times", "multiplied", "by", "divided", "over", "into", "and", "add", "subtract", "from",
    "multiply", "divide", "of", "the", "power", "to", "squared", "cubed", "half", "double", "twice", "triple",
    "thrice", "quarter", "root", "square", "cube", "what", "is", "whats", "what's", "percent", "mod", "modulo",
    "less", "more", "sum", "product", "difference", "negative", "point", "raised"})


def _num_words_in_math(q: str) -> str:
    toks = re.findall(r"[a-z']+|\d+(?:\.\d+)?|\S", q)
    if any(t.isalpha() and t not in _MATH_WORD_TOKENS for t in toks if re.fullmatch(r"[a-z']+", t)):
        return q  # has unrelated words: leave numbers as words (do not touch normal sentences)
    return words_to_numbers(q)


def normalize_math(query: str) -> str:
    q = _basic_clean(query)
    q = q.replace("×", "*").replace("÷", "/").replace("−", "-").replace("–", "-").replace("—", "-")
    q = re.sub(r"(?<=\d)\s*[x×]\s*(?=[\d(])", " * ", q)                  # 3 x 4
    q = re.sub(r"(\d+)\s*!(?!=)", r"factorial(\1)", q)
    q = strip_filler(q)
    q = _num_words_in_math(q)
    n = r"(\d+(?:\.\d+)?)"

    # percentages
    q = re.sub(rf"^(?:what\s+)?percent(?:age)?\s+(?:is\s+|of\s+)?{n}\s+(?:of|out of)\s+{n}$", r"(\1 / \2 * 100)", q)
    q = re.sub(rf"^{n}\s+is\s+what\s+percent(?:age)?\s+of\s+{n}$", r"(\1 / \2 * 100)", q)
    q = re.sub(rf"^{n}\s+out of\s+{n}\s+(?:in|as)\s+percent(?:age)?$", r"(\1 / \2 * 100)", q)
    q = re.sub(rf"^(?:tip|gst|vat|tax|service charge)\s+{n}\s*(?:%|percent)\s+(?:on|of|for)\s+{n}$",
               r"round(\2 * \1 / 100, 2)", q)
    q = re.sub(rf"^{n}\s*(?:%|percent)\s+(?:tip|gst|vat|tax|service charge)\s+(?:on|of|for)\s+{n}$",
               r"round(\2 * \1 / 100, 2)", q)
    q = re.sub(rf"^{n}\s*(?:%|percent)\s+(?:off|discount)\s+(?:on\s+|of\s+)?{n}$", r"(\2 * (1 - \1 / 100))", q)
    q = re.sub(rf"^{n}\s+(?:with|after)\s+{n}\s*(?:%|percent)\s+discount$", r"(\1 * (1 - \2 / 100))", q)
    q = re.sub(rf"^add\s+{n}\s*(?:%|percent)\s+(?:to|on)\s+{n}$", r"(\2 * (1 + \1 / 100))", q)
    q = re.sub(rf"^(?:subtract|remove|take off)\s+{n}\s*(?:%|percent)\s+(?:from|of)\s+{n}$",
               r"(\2 * (1 - \1 / 100))", q)
    q = re.sub(rf"^increase\s+{n}\s+by\s+{n}\s*(?:%|percent)$", r"(\1 * (1 + \2 / 100))", q)
    q = re.sub(rf"^decrease\s+{n}\s+by\s+{n}\s*(?:%|percent)$", r"(\1 * (1 - \2 / 100))", q)
    # 200 + 10% / 200 plus 10% (optionally followed by tax/gst words); 200 - 10% / 200 minus|less 10%
    q = re.sub(rf"{n}\s*(?:\+|plus|and)\s*{n}\s*(?:%|percent)(?:\s+(?:tax|gst|vat|tip|extra))?(?!\s*\d)",
               r"(\1 * (1 + \2 / 100))", q)
    q = re.sub(rf"{n}\s*(?:-|minus|less)\s*{n}\s*(?:%|percent)(?:\s+(?:discount|off))?(?!\s*\d)",
               r"(\1 * (1 - \2 / 100))", q)

    # roots, powers
    q = q.replace("√", "sqrt ")
    q = re.sub(rf"(?:cube\s+root\s+of|cbrt\s+of|cbrt)\s*\(?\s*{n}\s*\)?", r"(\1 ** (1/3))", q)
    q = re.sub(rf"(?:square\s+root\s+of|sqrt\s+of|root\s+of|sqrt|root)\s*\(?\s*(-?\d+(?:\.\d+)?)\s*\)?",
               r"sqrt(\1)", q)
    q = re.sub(rf"(?:square\s+of|sq\s+of)\s+{n}", r"(\1 ** 2)", q)
    q = re.sub(rf"cube\s+of\s+{n}", r"(\1 ** 3)", q)
    q = re.sub(rf"{n}\s+(?:squared|square)\b", r"(\1 ** 2)", q)
    q = re.sub(rf"{n}\s+cubed\b", r"(\1 ** 3)", q)
    q = re.sub(rf"{n}\s+to\s+the\s+power(?:\s+of)?\s+{n}", r"(\1 ** \2)", q)
    q = re.sub(rf"{n}\s+raised\s+to\s+(?:the\s+power\s+(?:of\s+)?)?{n}", r"(\1 ** \2)", q)

    # factorial, modulo, fractions of a number
    q = re.sub(r"(?:factorial\s+of|factorial)\s*\(?\s*(\d+)\s*\)?", r"factorial(\1)", q)
    q = re.sub(r"(\d+)\s*!", r"factorial(\1)", q)
    q = re.sub(rf"{n}\s+(?:mod|modulo)\s+{n}", r"(\1 % \2)", q)
    q = re.sub(rf"remainder\s+of\s+{n}\s+(?:divided\s+by|/|by)\s+{n}", r"(\1 % \2)", q)
    q = re.sub(rf"half\s+of\s+{n}", r"(\1 / 2)", q)
    q = re.sub(rf"(?:a\s+)?quarter\s+of\s+{n}", r"(\1 / 4)", q)
    q = re.sub(rf"(?:double|twice)\s+{n}", r"(\1 * 2)", q)
    q = re.sub(rf"(?:triple|thrice)\s+{n}", r"(\1 * 3)", q)
    q = re.sub(rf"(?:sum|total)\s+of\s+{n}\s+and\s+{n}", r"(\1 + \2)", q)
    q = re.sub(rf"(?:product)\s+of\s+{n}\s+and\s+{n}", r"(\1 * \2)", q)
    q = re.sub(rf"difference\s+(?:of|between)\s+{n}\s+and\s+{n}", r"(\1 - \2)", q)
    m = re.match(r"^(?:average|mean|avg)\s+(?:of\s+)?([\d.\s,]+(?:and[\s\d.,]+)?)$", q)
    if m:
        nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", m.group(1))]
        if len(nums) >= 2:
            q = "((" + " + ".join(_fmt_num(x) for x in nums) + f") / {len(nums)})"
    # chains of operator words: "5 plus 5 times 2", "10 minus 3 minus 2"
    if re.fullmatch(r"(?:[\d.()\s+\-*/%^]|plus|minus|times|multiplied by|divided by|over)+", q) and             re.search(r"[a-z]", q):
        q = re.sub(r"\bplus\b", "+", q)
        q = re.sub(r"\bminus\b", "-", q)
        q = re.sub(r"\b(?:times|multiplied by)\b", "*", q)
        q = re.sub(r"\b(?:divided by|over)\b", "/", q)
    q = re.sub(r"[\s?=!]+$", "", q).strip()
    return q


# ---------------------------------------------------------------------- timers
_DUR_UNIT = {"s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
             "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
             "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600}


def parse_duration(text: str):
    """'1h 30m', '1 hour 30 minutes', 'half an hour', 'an hour and a half', 'five minutes' -> seconds."""
    t = words_to_numbers(text.lower().strip())
    t = re.sub(r"\bquarter of an hour\b|\ba quarter hour\b", "15 minutes", t)
    t = re.sub(r"\bhalf an hour\b|\ba half hour\b|\bhalf hour\b", "30 minutes", t)
    t = re.sub(r"\b(?:an|a)\s+hour and a half\b", "90 minutes", t)
    t = re.sub(r"\b(\d+(?:\.\d+)?)\s*and a half\s+(hours?|hrs?|minutes?|mins?)\b", lambda m: f"{float(m.group(1)) + 0.5} {m.group(2)}", t)
    t = re.sub(r"\b(?:an|a)\s+(?=hour|minute|second|min\b|sec\b)", "1 ", t)
    t = re.sub(r"[,]|\band\b", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if not re.fullmatch(r"(?:\d+(?:\.\d+)?\s*[a-z]+\s*)+", t):
        return None
    total = 0.0
    for num, unit in re.findall(r"(\d+(?:\.\d+)?)\s*([a-z]+)", t):
        if unit not in _DUR_UNIT:
            return None
        total += float(num) * _DUR_UNIT[unit]
    return total if total > 0 else None


def _duration_text(seconds: float) -> str:
    if seconds % 3600 == 0:
        n, unit = seconds / 3600, "hour"
    elif seconds % 60 == 0:
        n, unit = seconds / 60, "minute"
    else:
        n, unit = seconds, "second"
    return f"{_fmt_num(n)} {unit}{'' if n == 1 else 's'}"


_T_OPEN = r"(?:please\s+|pls\s+)?(?:(?:can you|could you)\s+)?(?:(?:set|start|create|make|begin|run|put)\s+)?(?:me\s+)?(?:an?\s+|the\s+)?"
_T_SPLIT = re.compile(r"\s+(?:to|for|called|named|about|that)\s+")
_REMIND = r"(?:remind me|wake me up|wake me|alert me|ping me|notify me|tell me)"


def normalize_timer(query: str):
    """Canonical 'timer <n> <unit> [to <task>]' for many ways to ask for a timer, else None.
    Clock-time alarms ('alarm at 7 am', 'wake me up at 6') return 'alarm' (opens the alarm panel)."""
    q = _basic_clean(query)
    q = re.sub(r"[?!.]+$", "", q).strip()

    def build(dur_text, task=None):
        secs = parse_duration(dur_text)
        if secs is None:
            return None
        return f"timer {_duration_text(secs)}" + (f" to {task.strip()}" if task and task.strip() else "")

    # "remind me to call mom in 5 minutes" / "remind me in 5 min (to call mom)"
    m = re.match(rf"^{_T_OPEN}{_REMIND}\s+(?:to|about)\s+(.+?)\s+(?:in|after)\s+(.+)$", q)
    if m and parse_duration(m.group(2)):
        return build(m.group(2), m.group(1))
    m = re.match(rf"^{_T_OPEN}{_REMIND}\s+(?:in|after)\s+(.+)$", q)
    if m:
        parts = _T_SPLIT.split(m.group(1), maxsplit=1)
        return build(parts[0], parts[1] if len(parts) > 1 else None)
    # clock-time requests -> alarm panel
    if re.match(rf"^{_T_OPEN}(?:alarm|{_REMIND})\s+(?:for\s+|at\s+)?\d{{1,2}}(?::\d{{2}})?\s*(?:am|pm)?\b(?!\s*(?:min|sec|hour|hr))", q) \
            and not re.search(r"\d\s*(?:min|sec|hour|hr)", q):
        return "alarm"
    # "set a timer for 10 minutes (to eat)", "timer 1h 30m", "countdown 5 minutes", "alarm for 10 minutes"
    m = re.match(rf"^{_T_OPEN}(?:timer|countdown|alarm)\s*(?:for|of|in|:)?\s*(.+)$", q)
    if m:
        parts = _T_SPLIT.split(m.group(1), maxsplit=1)
        return build(parts[0], parts[1] if len(parts) > 1 else None)
    # "5 minute timer", "set a 10 min timer for pasta"
    m = re.match(rf"^{_T_OPEN}(.+?)\s+(?:timer|countdown)(?:\s+(?:to|for|called|named|about)\s+(.+))?$", q)
    if m:
        return build(m.group(1), m.group(2))
    return None


# ---------------------------------------------------------------- translation
def parse_translation_request(query: str, languages):
    """Return (phrase, source_lang|None, target_lang) for 'how do you say hello in spanish',
    'translate hello into french', 'hello in german', 'spanish for thank you'; None if it is not a
    translation request (so 'open spanish notes' is left alone)."""
    q = _basic_clean(query)
    q = re.sub(r"[?!.=]+$", "", q).strip()
    q = re.sub(r"\s+(?:please|pls)$", "", q)
    lang = "(" + "|".join(sorted((re.escape(l) for l in languages), key=len, reverse=True)) + ")"
    deco = r"(?:the\s+(?:word|phrase|sentence|text)\s+)?"
    m = re.match(rf"^(?:please\s+)?(?:(?:can|could|would)\s+you\s+)?translate\s+{deco}(?:from\s+{lang}\s+)?(.+?)\s+(?:to|into|in)\s+{lang}$", q)
    if m:
        return m.group(2).strip("'\" "), m.group(1), m.group(3)
    m = re.match(rf"^(?:how\s+(?:do|would|can|should)\s+(?:you|i|we|one)\s+(?:say|translate)|how\s+to\s+say|how\s+to\s+translate|"
                 rf"what(?:'s|\s+is|\s+would\s+be|\s+does)?|say|tell me|give me)\s+{deco}(.+?)\s+(?:in|to|into|for)\s+{lang}$", q)
    if m:
        return m.group(1).strip("'\" "), None, m.group(2)
    m = re.match(rf"^(?:the\s+)?{lang}\s+(?:for|word for|translation of|translation for|meaning of)\s+{deco}(.+)$", q)
    if m:
        return m.group(2).strip("'\" "), None, m.group(1)
    m = re.match(rf"^(.+?)\s+(?:in|to|into)\s+{lang}$", q)
    if m and not re.fullmatch(r"[\d\s.+\-*/%^()]+", m.group(1)):
        return m.group(1).strip("'\" "), None, m.group(2)
    return None


# ------------------------------------------------------------- system tuner
_TEMP_WORDS = r"(?:temp|temporary|tmp|junk|cache|trash|garbage)"
_DEVICE = r"(?:pc|computer|laptop|system|machine|windows|desktop|device)"


def normalize_tuner(query: str):
    """Everyday phrasings -> the exact phrases the tuner knows, or None."""
    raw = re.sub(r"\s+(?:please|pls)$", "", re.sub(r"^(?:please|pls)\s+", "", _basic_clean(query)))
    q = strip_filler(_basic_clean(query))
    q = re.sub(r"^(?:please|pls)\s+", "", q)
    q = re.sub(r"\s+(?:please|pls)$", "", q)
    # clean temp files
    if re.fullmatch(rf"(?:clean|clear|delete|remove|empty|wipe|purge|free up|free|get rid of|erase)\s+(?:all\s+|my\s+|the\s+|some\s+)?"
                    rf"(?:{_TEMP_WORDS}(?:\s+(?:files?|folders?|data|cache|space|stuff))?|"
                    rf"(?:{_DEVICE}|disk|drive)(?:\s+(?:junk|space))?|(?:disk|drive)?\s*space|junk(?:\s+files?)?)", q) \
            and not re.fullmatch(r"(?:clear|empty)\s+(?:all\s+|my\s+|the\s+)?(?:cache|trash)", q):
        return "clean temp files"
    if re.fullmatch(rf"(?:speed up|boost|optimi[sz]e|fix|tune|tune up|make faster|refresh)\s+(?:up\s+)?(?:my\s+|the\s+)?{_DEVICE}", q):
        return "clean temp files"
    if re.fullmatch(rf"(?:my\s+|the\s+)?{_DEVICE}\s+(?:is\s+|feels\s+|has been\s+|keeps\s+|running\s+|getting\s+|gets\s+|became\s+|become\s+|too\s+|so\s+|very\s+|really\s+)*"
                    rf"(?:slow|slowly|laggy|lagging|lags|lag|sluggish|hanging|freezing|stuttering|crawling|slow af)", q) \
            or re.fullmatch(rf"(?:slow|laggy|sluggish)\s+{_DEVICE}", q) or re.fullmatch(rf"{_DEVICE}\s+(?:is\s+)?(?:running|working)\s+slow(?:ly)?", q):
        return "clean temp files"
    # show startup apps (read-only)
    if re.fullmatch(r"(?:show|list|get|display|see|view|check|what(?:'s| is| are)?|which|open)?\s*(?:me\s+)?(?:all\s+|my\s+|the\s+)?"
                    r"(?:programs|apps|applications|software|things|items|stuff)?\s*(?:that\s+|which\s+)?(?:(?:run|runs|running|start|starts|starting|launch|launches|launching|open|opens)\s+)?"
                    r"(?:at|on|during|in)?\s*(?:windows\s+)?(?:startup|start up|boot|login|log in|start-up)\s*(?:apps|programs|items|list|applications|entries)?", q) \
            and re.search(r"start ?-?up|boot|login|log in", q) and not re.search(r"\b(?:disable|remove|stop|turn off|prevent|kill|delete)\b", q):
        return "show startup apps"
    # disable one startup app
    m = re.match(r"^(?:disable|remove|stop|turn off|prevent|kill|delete|block|take off|untick)\s+(.+?)\s+"
                 r"(?:from\s+)?(?:(?:starting|running|launching|opening|loading|auto ?starting|auto ?launching)\s+)?"
                 r"(?:(?:at|on|during|in|when)\s+)?(?:windows\s+)?(?:startup|start up|boot|login|log in|start-up|windows starts|pc starts|computer starts|i log in)$", raw)
    if m:
        return f"disable {m.group(1).strip()} from startup"
    m = re.match(r"^(?:disable|remove|stop|prevent)\s+startup\s+(.+)$", q)
    if m:
        return f"disable startup {m.group(1).strip()}"
    return None


# ----------------------------------------------------------------- downloads
def normalize_download(query: str):
    """'my latest download', 'show the most recent downloaded file' -> 'open last download' / 'copy last download'."""
    q = strip_filler(_basic_clean(query))
    q = re.sub(r"^(?:please|pls)\s+", "", q)
    ref = r"(?:my\s+|the\s+|that\s+)?(?:last|latest|most recent|recent|newest|previous|recently)\s+(?:downloaded|download|downloads)(?:\s+(?:file|item|thing|one))?"
    if re.fullmatch(rf"(?:copy|duplicate)\s+{ref}", q):
        return "copy last download"
    if re.fullmatch(rf"(?:(?:open|launch|show|view|run|find|get|fetch|display|see|reveal|where(?:'s| is)?|go to|access)\s+(?:me\s+)?)?{ref}", q):
        return "open last download"
    if re.fullmatch(r"(?:open|show|view|find|get)\s+(?:my\s+|the\s+)?(?:file\s+)?i\s+(?:just\s+)?downloaded(?:\s+(?:last|just now|recently))?", q):
        return "open last download"
    return None
