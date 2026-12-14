"""Sandboxed loader for experiment definitions.

This module provides secure loading of experiment definition files by:
1. Validating the AST for security violations
2. Executing the code in an isolated subprocess with restricted environment
3. Extracting the Experiment object and converting to canonical JSON

The subprocess runs with:
- Empty environment (no secrets leaked)
- Restricted builtins (only math and typing)
- Resource limits (CPU time, memory, file descriptors)
- Timeout to prevent infinite loops
"""

import asyncio
import json
import logging
import os
import resource
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional

import daq
from .validator import validate_and_raise, SecurityViolation
from .dsl import Experiment

LOG = logging.getLogger(__name__)

# Resource limits for the subprocess
MAX_CPU_SECONDS = 2
MAX_MEMORY_MB = 128
MAX_FILE_DESCRIPTORS = 4
MAX_PROCESSES = 0  # No subprocess spawning
EXECUTION_TIMEOUT = 3  # seconds


class LoaderError(Exception):
    """Error during definition loading."""
    pass


def _set_resource_limits():
    """Set resource limits for the subprocess."""
    # CPU time limit
    resource.setrlimit(resource.RLIMIT_CPU, (MAX_CPU_SECONDS, MAX_CPU_SECONDS))

    # Memory limit
    max_mem = MAX_MEMORY_MB * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (max_mem, max_mem))

    # File descriptor limit
    resource.setrlimit(resource.RLIMIT_NOFILE, (MAX_FILE_DESCRIPTORS, MAX_FILE_DESCRIPTORS))

    # Process limit
    resource.setrlimit(resource.RLIMIT_NPROC, (MAX_PROCESSES, MAX_PROCESSES))


def _run_definition(source: str) -> str:
    """Execute definition code and return canonical JSON.

    This function runs inside the isolated subprocess.

    Args:
        source: Python source code.

    Returns:
        JSON string of the canonical Experiment representation.

    Raises:
        Exception: If execution fails.
    """
    # Set resource limits
    _set_resource_limits()

    # Validate AST for security
    validate_and_raise(source)

    # Set up restricted execution environment
    # Pre-import allowed modules and make them available
    import math
    import typing
    from daq.experiment import dsl as lfnp_experiment

    # Create a safe import function
    def safe_import(name, globals=None, locals=None, fromlist=(), level=0):
        """Restricted import that only allows pre-approved modules."""
        allowed_modules = {
            "lfnp_experiment": lfnp_experiment,
            "math": math,
            "typing": typing,
        }
        if name in allowed_modules:
            if fromlist:
                # Return specific attributes
                module = allowed_modules[name]
                for attr in fromlist:
                    if not hasattr(module, attr):
                        raise ImportError(f"Cannot import '{attr}' from '{name}'")
                return module
            return allowed_modules[name]
        raise ImportError(f"Import not allowed: {name}")

    restricted_globals = {
        "__builtins__": {
            # Basic types
            "True": True,
            "False": False,
            "None": None,
            "int": int,
            "float": float,
            "str": str,
            "bool": bool,
            "list": list,
            "dict": dict,
            "tuple": tuple,
            "set": set,
            # Useful functions
            "range": range,
            "len": len,
            "enumerate": enumerate,
            "zip": zip,
            "map": map,
            "filter": filter,
            "sorted": sorted,
            "reversed": reversed,
            "any": any,
            "all": all,
            "min": min,
            "max": max,
            "sum": sum,
            "abs": abs,
            "round": round,
            "isinstance": isinstance,
            "hasattr": hasattr,
            "getattr": getattr,
            "setattr": setattr,
            # Safe import
            "__import__": safe_import,
        },
        # Pre-imported modules
        "math": math,
        "typing": typing,
        "lfnp_experiment": lfnp_experiment,
    }

    # Add math functions to builtins for convenience
    for name in dir(math):
        if not name.startswith("_"):
            restricted_globals["__builtins__"][name] = getattr(math, name)

    # Add typing to builtins
    for name in dir(typing):
        if not name.startswith("_"):
            restricted_globals["__builtins__"][name] = getattr(typing, name)

    # Add lfnp_experiment classes to builtins
    for name in dir(lfnp_experiment):
        if not name.startswith("_"):
            restricted_globals["__builtins__"][name] = getattr(lfnp_experiment, name)

    # Execute the definition code
    exec(source, restricted_globals, restricted_globals)

    # Extract the Experiment object
    # Convention: the last expression should be an Experiment instance
    # Or look for a variable named 'experiment' or 'exp'
    experiment = None
    for name in ["experiment", "exp", "exp"]:
        if name in restricted_globals:
            candidate = restricted_globals[name]
            if isinstance(candidate, Experiment):
                experiment = candidate
                break

    # If not found, check the last statement
    if experiment is None:
        # Try to find any Experiment instance in the namespace
        for value in restricted_globals.values():
            if isinstance(value, Experiment):
                experiment = value
                break

    if experiment is None:
        raise LoaderError("No Experiment object found in definition")

    # Validate the experiment
    errors = experiment.validate()
    if errors:
        raise LoaderError(f"Validation errors: {'; '.join(errors)}")

    # Convert to canonical JSON
    return experiment.to_json()


async def load_definition(source: str) -> Dict[str, Any]:
    """Load and validate an experiment definition securely.

    Args:
        source: Python source code of the definition.

    Returns:
        Dictionary with:
        - "experiment": Dict representation of the experiment
        - "canonical_json": Canonical JSON string
        - "source_hash": SHA256 hash of the source code

    Raises:
        SecurityViolation: If AST validation fails.
        LoaderError: If loading or execution fails.
        asyncio.TimeoutError: If execution times out.
    """
    import hashlib

    # Calculate source hash
    source_hash = hashlib.sha256(source.encode()).hexdigest()

    # Validate AST first (in this process, fast check)
    validate_and_raise(source)

    # Execute in isolated subprocess
    loop = asyncio.get_event_loop()

    def _run_in_subprocess():
        """Run the definition in a subprocess."""
        # Create a temporary file for the source
        with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as f:
            f.write(source)
            source_file = f.name

        try:
            # Get the daq package root
            import daq
            daq_root = Path(daq.__file__).parent.parent

            # Run the loader in a subprocess
            cmd = [
                sys.executable,
                "-c",
                f"""
import sys
sys.path.insert(0, "{daq_root}")
from daq.experiment.loader import _run_definition
with open("{source_file}") as f:
    source = f.read()
result = _run_definition(source)
print(result)
""",
            ]

            # Set up environment
            env = {
                "PATH": os.environ.get("PATH", ""),
                "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
            }

            # Run with timeout
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=EXECUTION_TIMEOUT,
                env=env,
            )

            if result.returncode != 0:
                error_msg = result.stderr.strip()
                raise LoaderError(f"Subprocess failed: {error_msg}")

            return result.stdout.strip()

        finally:
            # Clean up temp file
            try:
                os.unlink(source_file)
            except:
                pass

    try:
        canonical_json = await asyncio.wait_for(
            loop.run_in_executor(None, _run_in_subprocess),
            timeout=EXECUTION_TIMEOUT,
        )
    except asyncio.TimeoutError:
        raise asyncio.TimeoutError(f"Definition execution timed out after {EXECUTION_TIMEOUT}s")
    except subprocess.TimeoutExpired:
        raise asyncio.TimeoutError(f"Definition execution timed out after {EXECUTION_TIMEOUT}s")

    # Parse the JSON
    try:
        experiment_dict = json.loads(canonical_json)
    except json.JSONDecodeError as e:
        raise LoaderError(f"Failed to parse canonical JSON: {e}")

    return {
        "experiment": experiment_dict,
        "canonical_json": canonical_json,
        "source_hash": source_hash,
    }


async def preview_definition(source: str) -> Dict[str, Any]:
    """Preview a definition without saving it.

    This is a convenience wrapper around load_definition() for the
    Plan View UI feature.

    Args:
        source: Python source code of the definition.

    Returns:
        Same as load_definition().
    """
    return await load_definition(source)


# Need to import subprocess at module level for the executor
import subprocess
