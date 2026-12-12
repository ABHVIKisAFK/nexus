import ast
import math
import operator
from pathlib import Path

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_MATH_FUNCS = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "sqrt": math.sqrt,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "log": math.log,
    "log10": math.log10,
    "exp": math.exp,
    "floor": math.floor,
    "ceil": math.ceil,
}

_MATH_CONSTS = {
    "pi": math.pi,
    "e": math.e,
}

def _eval_node(node):
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.Name) and node.id in _MATH_CONSTS:
        return _MATH_CONSTS[node.id]
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_node(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("Exponent too large.")
        return _BIN_OPS[type(node.op)](left, right)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        fn = _MATH_FUNCS.get(node.func.id)
        if not fn:
            raise ValueError(f"Unsupported function: {node.func.id}")
        args = [_eval_node(a) for a in node.args]
        return fn(*args)
    raise ValueError("Unsupported or unsafe math expression.")

def safe_eval(expr: str) -> dict:
    s = (expr or "").strip()
    if not s:
        return {"ok": False, "error": "Expression is empty."}
    if len(s) > 300:
        return {"ok": False, "error": "Expression too long."}
    try:
        parsed = ast.parse(s, mode="eval")
        val = _eval_node(parsed)
        return {"ok": True, "expression": s, "result": val}
    except ZeroDivisionError:
        return {"ok": False, "expression": s, "error": "Division by zero."}
    except Exception as exc:
        return {"ok": False, "expression": s, "error": str(exc)[:200]}

_LENGTH_TO_M = {
    "mm": 0.001,
    "cm": 0.01,
    "m": 1.0,
    "km": 1000.0,
    "in": 0.0254,
    "inch": 0.0254,
    "inches": 0.0254,
    "ft": 0.3048,
    "feet": 0.3048,
}

_MASS_TO_KG = {
    "g": 0.001,
    "kg": 1.0,
    "lb": 0.45359237,
    "lbs": 0.45359237,
    "oz": 0.028349523125,
}

def convert_unit(value: float, from_unit: str, to_unit: str) -> dict:
    u_from = (from_unit or "").strip().lower()
    u_to = (to_unit or "").strip().lower()
    val = float(value)

    if u_from in ("c", "f", "k") and u_to in ("c", "f", "k"):
        if u_from == "c":
            c = val
        elif u_from == "f":
            c = (val - 32.0) * 5.0 / 9.0
        else:
            c = val - 273.15
        if u_to == "c":
            out = c
        elif u_to == "f":
            out = (c * 9.0 / 5.0) + 32.0
        else:
            out = c + 273.15
        return {"ok": True, "value": val, "from": u_from, "to": u_to, "result": round(out, 4)}

    if u_from in _LENGTH_TO_M and u_to in _LENGTH_TO_M:
        meters = val * _LENGTH_TO_M[u_from]
        out = meters / _LENGTH_TO_M[u_to]
        return {"ok": True, "value": val, "from": u_from, "to": u_to, "result": round(out, 4)}

    if u_from in _MASS_TO_KG and u_to in _MASS_TO_KG:
        kg = val * _MASS_TO_KG[u_from]
        out = kg / _MASS_TO_KG[u_to]
        return {"ok": True, "value": val, "from": u_from, "to": u_to, "result": round(out, 4)}

    return {"ok": False, "error": f"Unsupported conversion: {from_unit} -> {to_unit}"}

def _tool_calculate_math(args: dict) -> dict:
    mode = (args.get("mode") or "eval").strip().lower()
    if mode == "convert":
        return convert_unit(
            value=args.get("value", 0),
            from_unit=args.get("from_unit", ""),
            to_unit=args.get("to_unit", ""),
        )
    return safe_eval(args.get("expression", ""))

SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "calculate_math",
            "description": "Evaluate safe arithmetic/math expressions or convert length, mass, and temperature units.",
            "parameters": {
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["eval", "convert"]},
                    "expression": {"type": "string"},
                    "value": {"type": "number"},
                    "from_unit": {"type": "string"},
                    "to_unit": {"type": "string"},
                },
                "required": [],
            },
        },
    }
]

TOOLS = {
    "calculate_math": _tool_calculate_math,
}
