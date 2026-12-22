import ast
import re
import math
import os
import json
from shellsense.core.logger import logger
from shellsense.services.phrasing import normalize_math

MAX_QUERY_LENGTH = 1000
MAX_EXPR_LENGTH = 256
MAX_EXPONENT_DIGITS = 10
MAX_EXPONENT_VALUE = 10 ** MAX_EXPONENT_DIGITS
MAX_RESULT_VALUE = 1e308
MAX_AST_DEPTH = 32
MAX_AST_NODES = 128

SAFE_MATH_CONSTANTS = {'pi', 'e'}
SAFE_MATH_CALLABLES = {'abs', 'round', 'pow', 'sqrt', 'sin', 'cos', 'tan', 'log', 'log10', 'log2', 'ln',
                       'exp', 'factorial', 'cbrt'}

def _sin_deg(x):
    return math.sin(math.radians(x))


def _cos_deg(x):
    return math.cos(math.radians(x))


def _tan_deg(x):
    if abs(math.cos(math.radians(x))) < 1e-12:
        raise ValueError("math domain error")
    return math.tan(math.radians(x))


def _factorial(n):
    if isinstance(n, float) and n.is_integer():
        n = int(n)
    if not isinstance(n, int) or n < 0:
        raise ValueError("math domain error")
    if n > 170:
        raise OverflowError("Result too large")
    return math.factorial(n)


SAFE_MATH_DICT = {
    'abs': abs,
    'round': round,
    'pow': math.pow,
    'sqrt': math.sqrt,
    # Everyday-calculator conventions: trig in degrees, log = base 10, ln = natural log
    'sin': _sin_deg,
    'cos': _cos_deg,
    'tan': _tan_deg,
    'log': math.log10,
    'log10': math.log10,
    'log2': math.log2,
    'ln': math.log,
    'factorial': _factorial,
    'cbrt': lambda x: math.copysign(abs(x) ** (1.0 / 3.0), x),
    'exp': math.exp,
    'pi': math.pi,
    'e': math.e,
}


class _UnsafeMathExpression(Exception):
    pass


def _safe_pow(base, exp):
    if isinstance(base, bool) or isinstance(exp, bool):
        raise TypeError("Unsupported operand type")
    if not isinstance(base, (int, float)) or not isinstance(exp, (int, float)):
        raise TypeError("Unsupported operand type")
    if math.isnan(base) or math.isnan(exp):
        raise ValueError("math domain error")
    if abs(exp) >= MAX_EXPONENT_VALUE:
        raise OverflowError("Result too large")
    if base == 0:
        if exp < 0:
            raise ZeroDivisionError("division by zero")
        return 1 if exp == 0 else 0
    if base == 1:
        return 1
    if base == -1:
        if isinstance(exp, int) or (isinstance(exp, float) and exp.is_integer()):
            return 1 if int(exp) % 2 == 0 else -1
        raise ValueError("math domain error")
    if base < 0 and isinstance(exp, float) and not exp.is_integer():
        raise ValueError("math domain error")

    abs_base = abs(base)
    if isinstance(abs_base, int) and abs_base.bit_length() > 1024:
        if exp > 0:
            raise OverflowError("Result too large")
        return 0.0
    if abs_base > 0:
        log10_est = float(exp) * math.log10(float(abs_base))
        if log10_est > 308.0:
            raise OverflowError("Result too large")
        if log10_est < -324.0:
            return 0.0

    res = base ** exp
    if isinstance(res, complex):
        raise ValueError("math domain error")
    return res


def _safe_math_pow(base, exp):
    return float(_safe_pow(base, exp))


def _validate_and_transform_math_ast(expr_eval: str) -> ast.Expression:
    tree = ast.parse(expr_eval, mode="eval")
    node_count = 0

    def _visit(node: ast.AST, depth: int) -> ast.AST:
        nonlocal node_count
        node_count += 1
        if depth > MAX_AST_DEPTH or node_count > MAX_AST_NODES:
            raise _UnsafeMathExpression("Expression too complex")

        if isinstance(node, ast.Expression):
            node.body = _visit(node.body, depth + 1)
            return node

        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise _UnsafeMathExpression("Invalid constant")
            return node

        if isinstance(node, ast.Name):
            if not isinstance(node.ctx, ast.Load) or node.id not in SAFE_MATH_CONSTANTS:
                raise _UnsafeMathExpression(f"Disallowed name: {node.id}")
            return node

        if isinstance(node, ast.UnaryOp):
            if not isinstance(node.op, (ast.UAdd, ast.USub)):
                raise _UnsafeMathExpression("Disallowed unary op")
            node.operand = _visit(node.operand, depth + 1)
            return node

        if isinstance(node, ast.BinOp):
            if not isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow)):
                raise _UnsafeMathExpression("Disallowed binary op")
            node.left = _visit(node.left, depth + 1)
            node.right = _visit(node.right, depth + 1)
            if isinstance(node.op, ast.Pow):
                return ast.Call(
                    func=ast.Name(id="_safe_pow", ctx=ast.Load()),
                    args=[node.left, node.right],
                    keywords=[],
                )
            return node

        if isinstance(node, ast.Call):
            if node.keywords or not isinstance(node.func, ast.Name):
                raise _UnsafeMathExpression("Disallowed call")
            if node.func.id not in SAFE_MATH_CALLABLES:
                raise _UnsafeMathExpression(f"Disallowed function: {node.func.id}")
            if len(node.args) == 0 or len(node.args) > 2:
                raise _UnsafeMathExpression("Invalid argument count")
            new_args = []
            for arg in node.args:
                if isinstance(arg, ast.Starred):
                    raise _UnsafeMathExpression("Disallowed starred arg")
                new_args.append(_visit(arg, depth + 1))
            node.args = new_args
            return node

        raise _UnsafeMathExpression(f"Disallowed AST node: {type(node).__name__}")

    transformed = _visit(tree, 0)
    ast.fix_missing_locations(transformed)
    return transformed

def clean_query(query: str) -> str:
    # Lowercase, strip punctuation like ? or = at the end
    q = query.lower().strip()
    q = re.sub(r'[?=\s]+$', '', q)
    # Remove fill words at the beginning
    q = re.sub(r'^(what is|calculate|compute|evaluate|please|do some math to verify|find|get)\s+', '', q)
    return q

def translate_to_expression(query: str) -> str:
    q = normalize_math(clean_query(query))
    
    # 1. Percentage: X % of Y or X percent of Y or X percentage of Y
    q = re.sub(r'(\d+(?:\.\d+)?)\s*(?:%|percent|percentage)\s+of\s+(\d+(?:\.\d+)?)', r'((\1 / 100) * \2)', q)
    
    # 2. Addition: add X and Y, sum of X and Y, sum X and Y
    q = re.sub(r'^(?:add|sum\s+of|sum)\s+(\d+(?:\.\d+)?)\s+and\s+(\d+(?:\.\d+)?)', r'(\1 + \2)', q)
    # X plus Y
    q = re.sub(r'(\d+(?:\.\d+)?)\s+plus\s+(\d+(?:\.\d+)?)', r'(\1 + \2)', q)
    
    # 3. Subtraction: subtract X from Y
    q = re.sub(r'^subtract\s+(\d+(?:\.\d+)?)\s+from\s+(\d+(?:\.\d+)?)', r'(\2 - \1)', q)
    # X minus Y / X subtract Y
    q = re.sub(r'(\d+(?:\.\d+)?)\s+(?:minus|subtract)\s+(\d+(?:\.\d+)?)', r'(\1 - \2)', q)
    
    # 4. Multiplication: multiply X by/and Y
    q = re.sub(r'^multiply\s+(\d+(?:\.\d+)?)\s+(?:by|and)\s+(\d+(?:\.\d+)?)', r'(\1 * \2)', q)
    # X times Y / X multiplied by Y
    q = re.sub(r'(\d+(?:\.\d+)?)\s*(?:times|multiplied\s+by)\s*(\d+(?:\.\d+)?)', r'(\1 * \2)', q)
    
    # 5. Division: divide X by Y
    q = re.sub(r'^divide\s+(\d+(?:\.\d+)?)\s+by\s+(\d+(?:\.\d+)?)', r'(\1 / \2)', q)
    # X divided by Y / X over Y
    q = re.sub(r'(\d+(?:\.\d+)?)\s*(?:divided\s+by|over)\s*(\d+(?:\.\d+)?)', r'(\1 / \2)', q)
    
    # 6. Power: X power Y, X raised to Y, X to the power of Y, X ^ Y
    q = re.sub(r'(\d+(?:\.\d+)?)\s*(?:\^|power|raised\s+to)\s*(\d+(?:\.\d+)?)', r'(\1 ** \2)', q)
    q = re.sub(r'(\d+(?:\.\d+)?)\s+to\s+the\s+power\s+of\s+(\d+(?:\.\d+)?)', r'(\1 ** \2)', q)
    
    # 7. Square root: square root of X, sqrt of X, sqrt X
    q = re.sub(r'(?:square\s+root\s+of|sqrt\s+of|sqrt)\s+(-?\d+(?:\.\d+)?)', r'sqrt(\1)', q)
    
    # 8. Logarithm: log of X
    q = re.sub(r'log\s+of\s+(-?\d+(?:\.\d+)?)', r'log(\1)', q)
    
    # 9. Trigonometry: sin of X, cos of X, tan of X
    q = re.sub(r'(?:sin|sine)\s+of\s+(-?\d+(?:\.\d+)?)', r'sin(\1)', q)
    q = re.sub(r'(?:cos|cosine)\s+of\s+(-?\d+(?:\.\d+)?)', r'cos(\1)', q)
    q = re.sub(r'(?:tan|tangent)\s+of\s+(-?\d+(?:\.\d+)?)', r'tan(\1)', q)
    
    return q

def is_math_expression(expression: str) -> bool:
    # Check if expression only contains valid math characters and function names
    clean_expr = expression.replace('**', '^')
    # Normalize scientific notation literals (e.g. 1e5, 1.5e-3) before stripping identifiers
    clean_expr = re.sub(r'\b\d+(?:\.\d+)?[eE][+-]?\d+\b', '0', clean_expr)
    # Remove all safe function/constant names (longest first, whole words)
    for name in sorted(SAFE_MATH_DICT.keys(), key=len, reverse=True):
        clean_expr = re.sub(rf'\b{re.escape(name)}\b', '', clean_expr)
    
    # Now check if it only contains digits, dots, spaces, and basic operators
    return bool(clean_expr.strip()) and bool(re.match(r'^[0-9+\-*/().,\s^%]+$', clean_expr))

def evaluate_help(query: str):
    q = query.lower().strip()
    if q in ('help', 'commands', 'functions', '?', 'list'):
        snippets = load_snippets()
        snippet_keys = ", ".join(f"<code>{k}</code>" for k in snippets.keys()) if snippets else "None"
        from shellsense.services.file_shortcuts_parser import load_file_shortcuts
        shortcuts = load_file_shortcuts()
        shortcut_keys = ", ".join(f"<code>{k}</code>" for k in shortcuts.keys()) if shortcuts else "None"
        help_html = (
            "<div style='line-height: 1.6; font-family: \"Segoe UI\", \"Inter\", sans-serif; color: #e2e8f0; font-size: 14px;'>"
            "<b style='color: #ffffff; font-size: 16px;'>Available Functions:</b> <span style='color: #94a3b8; font-size: 12px;'>(scroll for more)</span><br><br>"
            "<span style='color: #888888;'>•</span> <b>Math & Science</b>: Evaluates standard equations (e.g. <code>15% of 80</code>, <code>sqrt(144)</code>)<br>"
            "<span style='color: #888888;'>•</span> <b>Currency Exchange</b>: Converts currency rates (e.g. <code>100 usd to eur</code>)<br>"
            "<span style='color: #888888;'>•</span> <b>Timezone Conversion</b>: Translates local times (e.g. <code>10:30 am est to ist</code>)<br>"
            "<span style='color: #888888;'>•</span> <b>Unit Conversion</b>: Converts physical measurements (e.g. <code>10 miles to km</code>)<br>"
            "<span style='color: #888888;'>•</span> <b>Number Bases</b>: Converts numerical systems (e.g. <code>hex ff to binary</code>)<br>"
            "<span style='color: #888888;'>•</span> <b>Translation</b>: Translates words/phrases (e.g. <code>hello in tamil</code>)<br>"
            "<span style='color: #888888;'>•</span> <b>Snippets Copy/Paste</b>: Copies predefined text keys (e.g. <code>copy email</code>)<br>"
            "<span style='color: #888888;'>•</span> <b>File Shortcuts</b>: Opens or copies registered files (e.g. <code>open [key]</code>)<br>"
            "<span style='color: #888888;'>•</span> <b>Alarms & Timers</b>: Manages background count downs (e.g. <code>timer 5 minutes</code>)<br>"
            "<span style='color: #888888;'>•</span> <b>Instant File Finder</b>: Locates the most recent file (e.g. <code>open last download</code>)<br>"
            "<span style='color: #888888;'>•</span> <b>System Cleaner & Tuning</b>: Optimizes PC and boot apps (e.g. <code>clean temp files</code>, <code>show startup apps</code>)<br>"
            "<span style='color: #888888;'>•</span> <b>System OS Commands</b>: Controls Windows actions (e.g. <code>lock screen</code>, <code>shutdown in 1 hour</code>)<br>"
            "<span style='color: #888888;'>•</span> <b>Settings</b>: Changes the shortcut, startup and backups (type <code>settings</code>)"
            "</div>"
        )
        return True, help_html
    return False, None

def load_snippets():
    from shellsense.core.config_manager import ConfigManager
    snippets = ConfigManager.get_snippets()
    if snippets:
        return snippets
        
    from shellsense.core.config import SNIPPETS_PATH
    snippets_path = SNIPPETS_PATH
    
    if not os.path.exists(snippets_path):
        default_snippets = {
            "email": "user@example.com",
            "zoom": "https://zoom.us/j/1234567890",
            "address": "123 Main Street, City, Country",
            "phone": "+1-234-567-8900",
            "link": "https://github.com/VRK1106/ShellSense"
        }
        try:
            with open(snippets_path, 'w', encoding='utf-8') as f:
                json.dump(default_snippets, f, indent=4)
        except Exception as e:
            logger.warning(f"Failed to write default snippets to {snippets_path}: {e}")
            return default_snippets
        return default_snippets
        
    try:
        with open(snippets_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        logger.warning(f"Failed to load snippets from {snippets_path}: {e}")
        return {}

def evaluate_snippets(query: str):
    from shellsense.services.vault_service import VaultService
    
    q = query.lower().strip()
    clean_q = re.sub(r'^(?:copy\s+my|paste\s+my|get\s+my|show\s+my|my|copy|paste|get)\s+', '', q).strip()
    # A bare launcher verb is not a snippet name (it would match "Openrouter key" etc.)
    if not clean_q or clean_q in ('open', 'launch', 'start', 'run'):
        return False, None

    raw_snippets = load_snippets()
    if not raw_snippets:
        return False, None

    def _format_snippet_result(orig_key, val):
        if VaultService.is_encrypted(val):
            return True, f"Locked Snippet: {orig_key}|{val}"
        return True, f"Copied: {val}"

    # 1. Exact match check (case-insensitive & underscore-agnostic)
    clean_cmp = clean_q.replace('_', ' ')
    for orig_k, val in raw_snippets.items():
        k_cmp = orig_k.lower().strip().replace('_', ' ')
        if clean_cmp == k_cmp:
            return _format_snippet_result(orig_k, val)

    alias_map = {
        'pwd': 'password', 'pass': 'password', 'passwd': 'password',
        'first': 'primary', '1st': 'primary',
        'second': 'secondary', '2nd': 'secondary',
        'third': 'tertiary', '3rd': 'tertiary'
    }

    def tokenize(text):
        words = re.findall(r'[a-z0-9]+', text.lower())
        return [alias_map.get(w, w) for w in words]

    q_tokens = tokenize(clean_q)
    if not q_tokens:
        return False, None

    is_seeking_password = any(w in ('password', 'secret', 'pin') for w in q_tokens)

    # Whole-word matching: every meaningful word the user typed must be a word of the key.
    # (The last word may be a prefix of a key word, so matches appear while typing.)
    stop_words = {'the', 'a', 'an', 'of', 'for', 'to', 'in', 'on', 'is', 'my', 'me', 'please'}
    q_sig = [t for t in q_tokens if t not in stop_words] or q_tokens

    def _word_match(k_tokens):
        for i, t in enumerate(q_sig):
            if t in k_tokens:
                continue
            if i == len(q_sig) - 1 and len(t) >= 3 and any(kt.startswith(t) for kt in k_tokens):
                continue
            return False
        return True

    scored = []
    for orig_k, val in raw_snippets.items():
        k_tokens = tokenize(orig_k)
        if not _word_match(k_tokens):
            continue
        overlap = sum(1 for t in q_tokens if t in k_tokens) or 1

        precision = overlap / len(k_tokens) if k_tokens else 0
        recall = overlap / len(q_tokens) if q_tokens else 0
        score = (recall * 2.5) + precision

        # Substring / exact token sequence bonus
        if ' '.join(q_tokens) in ' '.join(k_tokens):
            score += 2.0
        elif ' '.join(k_tokens) in ' '.join(q_tokens):
            score += 1.5

        has_pwd = any(w in ('password', 'secret', 'pin') for w in k_tokens)
        if is_seeking_password:
            if has_pwd:
                score += 3.0
            else:
                score -= 2.0
        else:
            if has_pwd and 'password' not in q_tokens:
                score -= 1.0

        scored.append((score, orig_k, val))

    if not scored:
        if is_seeking_password:
            return True, f"Error: No password snippet found for '{clean_q}'."
        return False, None

    scored.sort(key=lambda x: x[0], reverse=True)
    top_score = scored[0][0]

    # If top match is clearly ahead of second place
    if len(scored) == 1 or top_score >= scored[1][0] + 0.30:
        return _format_snippet_result(scored[0][1], scored[0][2])

    top_ties = [x for x in scored if x[0] >= top_score - 0.20]
    if len(top_ties) == 1:
        return _format_snippet_result(top_ties[0][1], top_ties[0][2])

    items_html = ''.join([f"<br>{n}. <b>{t[1]}</b>" for n, t in enumerate(top_ties[:5], 1)])
    msg = f"<span style='color: #60a5fa;'>Multiple items match <b>'{clean_q}'</b>:</span>{items_html}<br><span style='color: #94a3b8; font-size: 11px;'>Press a number to choose, or type the exact name.</span>"
    return True, msg

def evaluate_math(query: str, execute: bool = False):
    """
    Translates and evaluates a math query safely.
    When execute is False, action evaluators return pure previews without side effects.
    Returns (success, result_or_error_msg)
    """
    if not isinstance(query, str) or not query.strip():
        return False, None

    is_help, help_res = evaluate_help(query)
    if is_help:
        return True, help_res

    # Try snippets next
    is_snippet, snippet_res = evaluate_snippets(query)
    if is_snippet:
        return True, snippet_res

    # Try last download finder next
    from shellsense.services.download_finder import evaluate_last_download
    is_download, download_res = evaluate_last_download(query, execute=execute)
    if is_download:
        return True, download_res

    # Try system tuner next
    from shellsense.services.system_tuner import evaluate_system_tuner
    is_tuner, tuner_res = evaluate_system_tuner(query, execute=execute)
    if is_tuner:
        return True, tuner_res

    # Try file shortcuts next
    from shellsense.services.file_shortcuts_parser import evaluate_file_shortcuts
    is_shortcut, shortcut_res = evaluate_file_shortcuts(query, execute=execute)
    if is_shortcut:
        return True, shortcut_res

    # Try app / folder launcher (after user's own shortcuts so aliases win)
    from shellsense.services.app_launcher import evaluate_app_launch
    is_app, app_res = evaluate_app_launch(query, execute=execute)
    if is_app:
        return True, app_res

    # Try background timers next
    from shellsense.services.timer_service import evaluate_timer
    is_timer, timer_res = evaluate_timer(query, execute=execute)
    if is_timer:
        return True, timer_res

    # Try date and city-time queries
    from shellsense.services.date_parser import evaluate_date
    is_date, date_res = evaluate_date(query)
    if is_date:
        return True, date_res

    # Try unit/currency/timezone/base conversions first
    from shellsense.services.conversion_parser import evaluate_conversion, evaluate_translation
    
    is_conv, conv_res = evaluate_conversion(query)
    if is_conv:
        return True, conv_res
        
    is_trans, trans_res = evaluate_translation(query, execute=execute)
    if is_trans:
        return True, trans_res

    if len(query) > MAX_QUERY_LENGTH:
        if is_math_expression(query[:MAX_EXPR_LENGTH]):
            return True, "Math error: Expression too long"
        return False, None

    try:
        expr = translate_to_expression(query)
        if not is_math_expression(expr):
            return False, None
        
        # Replace '^' with '**' for evaluation if any remain
        expr_eval = expr.replace('^', '**').strip()
        if len(expr_eval) > MAX_EXPR_LENGTH:
            return True, "Math error: Expression too long"

        # Validate AST strictly and rewrite '**' to bounded '_safe_pow'
        tree = _validate_and_transform_math_ast(expr_eval)
        code = compile(tree, "<math>", "eval")
        eval_ns = dict(SAFE_MATH_DICT)
        eval_ns['pow'] = _safe_math_pow
        eval_ns['_safe_pow'] = _safe_pow

        # Restricted evaluation: no builtins, whitelisted names only
        result = eval(code, {"__builtins__": {}}, eval_ns)

        if isinstance(result, bool):
            return False, None
        if isinstance(result, complex):
            return True, "Math error: math domain error"
        if isinstance(result, int):
            if result.bit_length() > 1024 or abs(result) > MAX_RESULT_VALUE:
                return True, "Result too large"
        elif isinstance(result, float):
            if math.isnan(result):
                return True, "Math error: math domain error"
            if math.isinf(result) or abs(result) > MAX_RESULT_VALUE:
                return True, "Result too large"

        # Format the result nicely
        if isinstance(result, float):
            if result.is_integer():
                result = int(result)
            else:
                result = round(result, 6)
                
        return True, str(result)
    except ZeroDivisionError:
        return True, "Math error: Division by zero"
    except OverflowError:
        return True, "Result too large"
    except ValueError as e:
        return True, f"Math error: {e}"
    except (_UnsafeMathExpression, SyntaxError, TypeError, RecursionError, MemoryError):
        return False, None
    except Exception as e:
        logger.debug(f"Math evaluation error: {type(e).__name__}")
        return False, None
