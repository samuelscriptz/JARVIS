"""AST-based coding intelligence tools for J.A.R.V.I.S."""

from __future__ import annotations

import ast
import os
from pathlib import Path

import config
from tools.base import register_tool

_SKIP_DIRS = {".venv", "venv", "node_modules", "__pycache__", ".git", ".pytest_cache"}


def _resolve_target(path_str: str) -> Path:
    p = Path(path_str)
    if not p.is_absolute():
        p = config.BASE_DIR / p
    resolved = p.resolve()
    allowed_roots = [config.BASE_DIR.resolve(), config.WORKSPACE_DIR.resolve()]
    if not any(resolved == root or str(resolved).startswith(str(root) + os.sep) for root in allowed_roots):
        raise PermissionError(f"Access denied: '{path_str}' is outside authorized JARVIS directories.")
    return resolved


@register_tool(
    name="code_parse_symbols",
    description=(
        "Parse a Python source file's AST and list its imports, classes, methods, "
        "top-level functions, and top-level variables with line numbers."
    ),
    parameters={
        "filepath": {
            "type": "str",
            "description": "Absolute or project-relative path to the Python file.",
            "required": True,
        },
    },
    risk_level="safe",
)
def code_parse_symbols(filepath: str) -> str:
    try:
        p = _resolve_target(filepath)
        if not p.exists() or not p.is_file():
            return f"File not found: {filepath}"

        source = p.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(p))

        imports: list[str] = []
        classes: list[str] = []
        functions: list[str] = []
        variables: list[str] = []

        for node in tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports.append(alias.name)
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                syms = ", ".join(a.name for a in node.names)
                imports.append(f"{mod} ({syms})")
            elif isinstance(node, ast.ClassDef):
                methods = [
                    n.name for n in node.body
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                ]
                classes.append(f"{node.name} L{node.lineno} [methods: {', '.join(methods) or 'none'}]")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                args = ", ".join(a.arg for a in node.args.args)
                functions.append(f"{node.name}({args}) L{node.lineno}")
            elif isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        variables.append(f"{t.id} L{node.lineno}")

        lines = [f"File: {p}"]
        if imports:
            lines.append("\nImports:\n  - " + "\n  - ".join(imports[:30]))
        if classes:
            lines.append("\nClasses:\n  - " + "\n  - ".join(classes))
        if functions:
            lines.append("\nFunctions:\n  - " + "\n  - ".join(functions))
        if variables:
            lines.append("\nVariables:\n  - " + "\n  - ".join(variables[:25]))
        return "\n".join(lines)
    except SyntaxError as exc:
        return f"SyntaxError parsing '{filepath}': {exc}"
    except Exception as exc:
        return f"Failed to parse '{filepath}': {exc}"


@register_tool(
    name="code_search_symbols",
    description=(
        "Search Python class, function, and method definitions across a project directory "
        "by symbol name or substring."
    ),
    parameters={
        "query": {
            "type": "str",
            "description": "Symbol name or substring to search for.",
            "required": True,
        },
        "root_dir": {
            "type": "str",
            "description": "Directory to search (defaults to JARVIS project root).",
            "required": False,
        },
    },
    risk_level="safe",
)
def code_search_symbols(query: str, root_dir: str = ".") -> str:
    try:
        root = _resolve_target(root_dir or ".")
        if not root.exists():
            return f"Directory not found: {root_dir}"

        q = query.strip().lower()
        if not q:
            return "Query cannot be empty."

        matches: list[str] = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
            for fname in filenames:
                if not fname.endswith(".py"):
                    continue
                fpath = Path(dirpath) / fname
                try:
                    tree = ast.parse(fpath.read_text(encoding="utf-8"), filename=str(fpath))
                except Exception:
                    continue

                rel = os.path.relpath(fpath, root)
                for node in ast.walk(tree):
                    if isinstance(node, ast.ClassDef) and q in node.name.lower():
                        matches.append(f"[CLASS] {node.name} -> {rel}:{node.lineno}")
                    elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and q in node.name.lower():
                        matches.append(f"[FUNC] {node.name} -> {rel}:{node.lineno}")
                if len(matches) >= 50:
                    break
            if len(matches) >= 50:
                break

        if not matches:
            return f"No symbols matching '{query}' found in '{root}'."
        return f"Found {len(matches)} symbol match(es) for '{query}':\n  - " + "\n  - ".join(matches)
    except Exception as exc:
        return f"Symbol search failed: {exc}"
