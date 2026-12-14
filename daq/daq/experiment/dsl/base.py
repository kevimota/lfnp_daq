"""Base class for DSL objects providing JSON serialization."""

from typing import Any, Dict
import json


class DSLBase:
    """Base class for all DSL objects.

    Provides common functionality for JSON serialization and validation.
    """

    def to_dict(self) -> Dict[str, Any]:
        """Convert object to dictionary for JSON serialization.

        Returns:
            Dictionary representation of the object.
        """
        raise NotImplementedError("Subclasses must implement to_dict()")

    def to_json(self, indent: int = 2) -> str:
        """Convert object to JSON string.

        Args:
            indent: JSON indentation level.

        Returns:
            JSON string representation.
        """
        return json.dumps(self.to_dict(), indent=indent)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]):
        """Create object from dictionary.

        Args:
            data: Dictionary representation.

        Returns:
            Instance of the class.
        """
        raise NotImplementedError("Subclasses must implement from_dict()")

    @classmethod
    def from_json(cls, json_str: str):
        """Create object from JSON string.

        Args:
            json_str: JSON string representation.

        Returns:
            Instance of the class.
        """
        return cls.from_dict(json.loads(json_str))
