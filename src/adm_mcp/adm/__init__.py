"""Asustor ADM NAS tools (system, storage/RAID, and read-only file metadata)."""

from .files import list_directory, search_files
from .storage import get_raid_status, get_storage_usage, list_disks
from .system import get_system_info

ADM_TOOLS = [
    get_system_info,
    list_disks,
    get_storage_usage,
    get_raid_status,
    list_directory,
    search_files,
]

__all__ = [
    "ADM_TOOLS",
    "get_system_info",
    "list_disks",
    "get_storage_usage",
    "get_raid_status",
    "list_directory",
    "search_files",
]
