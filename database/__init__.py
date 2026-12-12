"""Central business database package for AI Software House."""

from database.db import BusinessDatabase
from database.models import APPROVAL_ACTION_TYPES, LEAD_STAGES, TARGET_INDUSTRIES

__all__ = [
    "BusinessDatabase",
    "LEAD_STAGES",
    "TARGET_INDUSTRIES",
    "APPROVAL_ACTION_TYPES",
]
