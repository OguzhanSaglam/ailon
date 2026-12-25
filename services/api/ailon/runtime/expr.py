"""Workflow koşulları ve {{şablon}} çözümü. eval kullanılmaz; yalnızca beyaz listedeki AST düğümleri yorumlanır."""
import ast
import operator
import re
from typing import Any

from ..core.errors import invalid
from ..core.i18n import t as _t

_OPS = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
        ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b}
_FUNCS = {"len": len, "lower": lambda s: str(s).lower(), "contains": lambda a, b: str(b).lower() in str(a).lower(), "number": float}


def _get(obj: Any, key: Any) -> Any:
    if isinstance(obj, dict):
        return obj.get(key)
    if isinstance(obj, (list, str)) and isinstance(key, int) and -len(obj) <= key < len(obj):
        return obj[key]
    return None


def _ev(n: ast.AST, scope: dict) -> Any:
    match n:
        case ast.Expression():
            return _ev(n.body, scope)
        case ast.Constant():
            return n.value
        case ast.Name():
            if n.id in ("true", "false", "null"):
                return {"true": True, "false": False, "null": None}[n.id]
            if n.id not in scope:
                raise invalid(_t("Unknown name in condition: {}", n.id))
            return scope[n.id]
        case ast.Attribute():
            return _get(_ev(n.value, scope), n.attr)
        case ast.Subscript():
            return _get(_ev(n.value, scope), _ev(n.slice, scope))
        case ast.BoolOp():
            vals = (_ev(v, scope) for v in n.values)
            return all(vals) if isinstance(n.op, ast.And) else any(vals)
        case ast.UnaryOp(op=ast.Not()):
            return not _ev(n.operand, scope)
        case ast.UnaryOp(op=ast.USub()):
            return -_ev(n.operand, scope)
        case ast.List() | ast.Tuple():
            return [_ev(e, scope) for e in n.elts]
        case ast.Compare():
            left = _ev(n.left, scope)
            for op, c in zip(n.ops, n.comparators, strict=True):
                right = _ev(c, scope)
                try:
                    if type(op) not in _OPS or not _OPS[type(op)](left, right):
                        return False
                except TypeError:
                    return False
                left = right
            return True
        case ast.Call(func=ast.Name(id=name)) if name in _FUNCS and not n.keywords:
            return _FUNCS[name](*[_ev(a, scope) for a in n.args])
    raise invalid(_t("Expression not allowed in a condition: {}", type(n).__name__))


def parse(expression: str) -> ast.Expression:
    if len(expression) > 500:
        raise invalid(_t("The condition is too long."))
    try:
        return ast.parse(expression.strip().replace("&&", " and ").replace("||", " or "), mode="eval")
    except SyntaxError as e:
        raise invalid(_t("The condition could not be parsed: {}", expression)) from e


def evaluate(expression: str, scope: dict) -> Any:
    try:
        return _ev(parse(expression), scope)
    except (TypeError, ValueError, RecursionError) as e:
        raise invalid(_t("The condition could not be evaluated: {} ({})", expression, e)) from e


_T = re.compile(r"\{\{\s*((?:(?!\}\}).)+?)\s*\}\}")


def render(value: Any, scope: dict) -> Any:
    if isinstance(value, str):
        if m := _T.fullmatch(value.strip()):
            return evaluate(m.group(1), scope)

        def one(m: re.Match) -> str:
            v = evaluate(m.group(1), scope)
            if isinstance(v, (dict, list)):
                from ..core.db import dumps
                return dumps(v)
            return "" if v is None else str(v)
        return _T.sub(one, value)
    if isinstance(value, dict):
        return {k: render(v, scope) for k, v in value.items()}
    if isinstance(value, list):
        return [render(v, scope) for v in value]
    return value
