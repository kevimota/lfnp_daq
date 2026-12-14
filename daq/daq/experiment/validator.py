"""AST validator for experiment definitions.

This module provides security validation for experiment definition files
by analyzing the Python AST before execution. It checks for forbidden
constructs like:
- Importing dangerous modules (os, sys, subprocess, etc.)
- Accessing dunder attributes (__class__, __bases__, etc.)
- Using dangerous builtins (eval, exec, __import__, etc.)
- Accessing file system or network operations

The validator ensures that definition files can only use the allowed DSL
and cannot perform malicious operations.
"""

import ast
from typing import List, Set


# Forbidden module imports
FORBIDDEN_IMPORTS: Set[str] = {
    "os",
    "sys",
    "subprocess",
    "shutil",
    "socket",
    "ctypes",
    "io",
    "pathlib",
    "tempfile",
    "pickle",
    "marshal",
    "code",
    "codeop",
    "compile",
    "compileall",
    "importlib",
    "inspect",
    "trace",
    "pdb",
    "profile",
    "traceback",
    "signal",
    "threading",
    "multiprocessing",
    "asyncio",
    "concurrent",
    "email",
    "http",
    "urllib",
    "ftplib",
    "smtplib",
    "xmlrpc",
    "socketserver",
    "xml",
    "html",
    "cgi",
    "cgitb",
}

# Forbidden builtin functions
FORBIDDEN_BUILTINS: Set[str] = {
    "eval",
    "exec",
    "compile",
    "__import__",
    "globals",
    "locals",
    "vars",
    "dir",
    "getattr",
    "setattr",
    "delattr",
    "hasattr",
    "type",  # Can be used to access __class__
    "open",
    "input",
    "breakpoint",
    "exit",
    "quit",
    "help",
    "memoryview",
    "bytearray",
}

# Forbidden attribute patterns (dunder access)
FORBIDDEN_ATTRS: Set[str] = {
    "__class__",
    "__bases__",
    "__subclasses__",
    "__mro__",
    "__init__",
    "__new__",
    "__dict__",
    "__module__",
    "__doc__",
    "__qualname__",
    "__code__",
    "__globals__",
    "__builtins__",
    "__import__",
    "__loader__",
    "__spec__",
    "__package__",
    "__file__",
    "__cached__",
    "__path__",
    "__getattribute__",
    "__setattr__",
    "__delattr__",
    "__getattr__",
    "__dir__",
    "__reduce__",
    "__reduce_ex__",
    "__getstate__",
    "__setstate__",
}

# Allowed imports (whitelist)
ALLOWED_IMPORTS: Set[str] = {
    "lfnp_experiment",
    "math",
    "typing",
}


class SecurityViolation(Exception):
    """Raised when a security violation is detected."""

    def __init__(self, message: str, line: int, col: int):
        super().__init__(message)
        self.line = line
        self.col = col


class ASTValidator(ast.NodeVisitor):
    """AST visitor that checks for security violations."""

    def __init__(self):
        self.violations: List[SecurityViolation] = []

    def _add_violation(self, node: ast.AST, message: str):
        """Add a security violation."""
        self.violations.append(
            SecurityViolation(message, getattr(node, "lineno", 0), getattr(node, "col_offset", 0))
        )

    def visit_Import(self, node: ast.Import):
        """Check import statements."""
        for alias in node.names:
            module_name = alias.name.split(".")[0]
            if module_name in FORBIDDEN_IMPORTS:
                self._add_violation(node, f"Forbidden import: {alias.name}")
            elif module_name not in ALLOWED_IMPORTS and not alias.name.startswith("lfnp_experiment"):
                self._add_violation(node, f"Import not in whitelist: {alias.name}")
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom):
        """Check from ... import statements."""
        if node.module:
            module_name = node.module.split(".")[0]
            if module_name in FORBIDDEN_IMPORTS:
                self._add_violation(node, f"Forbidden import from: {node.module}")
            elif module_name not in ALLOWED_IMPORTS and not node.module.startswith("lfnp_experiment"):
                self._add_violation(node, f"Import not in whitelist: {node.module}")
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call):
        """Check function calls for forbidden builtins."""
        if isinstance(node.func, ast.Name):
            if node.func.id in FORBIDDEN_BUILTINS:
                self._add_violation(node, f"Forbidden builtin: {node.func.id}")
        elif isinstance(node.func, ast.Attribute):
            if node.func.attr in FORBIDDEN_BUILTINS:
                self._add_violation(node, f"Forbidden method: {node.func.attr}")
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute):
        """Check attribute access for forbidden dunder attributes."""
        if node.attr in FORBIDDEN_ATTRS:
            self._add_violation(node, f"Forbidden attribute access: {node.attr}")
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name):
        """Check name references for forbidden builtins."""
        if node.id in FORBIDDEN_BUILTINS:
            self._add_violation(node, f"Forbidden name: {node.id}")
        self.generic_visit(node)


def validate_ast(source: str) -> List[SecurityViolation]:
    """Validate Python source code for security violations.

    Args:
        source: Python source code string.

    Returns:
        List of SecurityViolation objects. Empty list means valid.

    Raises:
        SyntaxError: If the source code has syntax errors.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        raise SyntaxError(f"Syntax error in definition: {e}") from e

    validator = ASTValidator()
    validator.visit(tree)
    return validator.violations


def validate_and_raise(source: str) -> None:
    """Validate Python source code and raise on violations.

    Args:
        source: Python source code string.

    Raises:
        SecurityViolation: If any security violation is detected.
        SyntaxError: If the source code has syntax errors.
    """
    violations = validate_ast(source)
    if violations:
        # Raise the first violation
        v = violations[0]
        raise SecurityViolation(
            f"Security violation at line {v.line}, col {v.col}: {v}",
            v.line,
            v.col,
        )
