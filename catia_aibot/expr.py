"""Güvenli matematik ifadesi değerlendirici (section_family formülleri için).

Yalnız sayılar, verilen değişkenler, + - * / // % **, karşılaştırma, and/or/not, 'a if k else b' ve izin verilen
fonksiyonlar. Öznitelik erişimi, indeksleme, lambda, içe aktarma vb. yok — kod çalıştırılamaz.
"""
from __future__ import annotations

import ast
import math
from typing import Any, Callable


def smoothstep(e0: float, e1: float, v: float) -> float:
    if e1 == e0:
        return 1.0 if v >= e1 else 0.0
    t = min(1.0, max(0.0, (v - e0) / (e1 - e0)))
    return t * t * (3 - 2 * t)


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


FUNCS: dict[str, Callable] = {
    "min": min, "max": max, "abs": abs, "sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "atan2": math.atan2, "exp": math.exp, "log": math.log, "radians": math.radians, "degrees": math.degrees,
    "smoothstep": smoothstep, "lerp": lerp, "clamp": clamp, "pi": math.pi,
}

_BIN = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
        ast.Div: lambda a, b: a / b, ast.FloorDiv: lambda a, b: a // b, ast.Mod: lambda a, b: a % b}
_CMP = {ast.Lt: lambda a, b: a < b, ast.LtE: lambda a, b: a <= b, ast.Gt: lambda a, b: a > b,
        ast.GtE: lambda a, b: a >= b, ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b}


class ExprError(ValueError):
    pass


def evaluate(expr: str | float | int, names: dict[str, Any]) -> float:
    if isinstance(expr, (int, float)):
        return float(expr)
    if len(str(expr)) > 500:
        raise ExprError("İfade çok uzun.")
    try:
        tree = ast.parse(str(expr), mode="eval")
    except SyntaxError as exc:
        raise ExprError(f"Sözdizimi hatası: {expr!r}") from exc
    env = {**FUNCS, **names}

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            return float(n.value)  # tamsayı üsleri sınırsız büyüyüp kilitlenmesin
        if isinstance(n, ast.Name):
            if n.id not in env:
                raise ExprError(f"Bilinmeyen ad '{n.id}' ({expr!r}).")
            return env[n.id]
        if isinstance(n, ast.BinOp):
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Pow):
                if abs(b) > 10:
                    raise ExprError("Üs en fazla 10 olabilir.")
                return a ** b
            fn = _BIN.get(type(n.op))
            if fn is None:
                raise ExprError(f"İzin verilmeyen işlem ({expr!r}).")
            return fn(a, b)
        if isinstance(n, ast.UnaryOp):
            v = ev(n.operand)
            if isinstance(n.op, ast.USub):
                return -v
            if isinstance(n.op, ast.UAdd):
                return v
            if isinstance(n.op, ast.Not):
                return not v
        if isinstance(n, ast.Compare):
            left = ev(n.left)
            for op, right in zip(n.ops, n.comparators):
                r = ev(right)
                if not _CMP[type(op)](left, r):
                    return False
                left = r
            return True
        if isinstance(n, ast.BoolOp):
            vals = [ev(v) for v in n.values]
            return all(vals) if isinstance(n.op, ast.And) else any(vals)
        if isinstance(n, ast.IfExp):
            return ev(n.body) if ev(n.test) else ev(n.orelse)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and not n.keywords:
            fn = env.get(n.func.id)
            if not callable(fn):
                raise ExprError(f"Bilinmeyen fonksiyon '{n.func.id}' ({expr!r}).")
            return fn(*[ev(a) for a in n.args])
        raise ExprError(f"İzin verilmeyen ifade öğesi: {type(n).__name__} ({expr!r}).")

    try:
        v = ev(tree)
    except (ZeroDivisionError, OverflowError, ValueError, TypeError) as exc:
        if isinstance(exc, ExprError):
            raise
        raise ExprError(f"Hesaplanamadı: {expr!r} ({exc})") from None
    if isinstance(v, bool):
        return float(v)
    if not isinstance(v, (int, float)) or v != v or abs(v) > 1e9:
        raise ExprError(f"Geçersiz sonuç: {expr!r} -> {v!r}")
    return float(v)
