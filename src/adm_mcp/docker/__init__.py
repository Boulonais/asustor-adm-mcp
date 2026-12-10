"""Docker Engine monitoring and opt-in write tools."""

from .containers import (
    demux_docker_logs,
    get_container_logs,
    get_container_stats,
    get_container_top,
    inspect_container,
    list_compose_projects,
    list_container_stats,
    list_containers,
    parse_container_stats,
    restart_container,
)
from .resources import (
    inspect_image,
    inspect_network,
    inspect_volume,
    list_images,
    list_networks,
    list_volumes,
)
from .system import (
    EVENT_TYPES,
    get_docker_disk_usage,
    get_docker_events,
    get_docker_info,
    parse_docker_df,
)

DOCKER_READ_TOOLS = [
    list_containers,
    list_compose_projects,
    inspect_container,
    get_container_stats,
    list_container_stats,
    get_container_top,
    get_container_logs,
    list_images,
    inspect_image,
    list_networks,
    inspect_network,
    list_volumes,
    inspect_volume,
    get_docker_info,
    get_docker_disk_usage,
    get_docker_events,
]

DOCKER_WRITE_TOOLS = [
    restart_container,
]

__all__ = [
    "DOCKER_READ_TOOLS",
    "DOCKER_WRITE_TOOLS",
    "EVENT_TYPES",
    "list_containers",
    "list_compose_projects",
    "inspect_container",
    "parse_container_stats",
    "get_container_stats",
    "list_container_stats",
    "get_container_top",
    "demux_docker_logs",
    "get_container_logs",
    "restart_container",
    "list_images",
    "inspect_image",
    "list_networks",
    "inspect_network",
    "list_volumes",
    "inspect_volume",
    "get_docker_info",
    "get_docker_disk_usage",
    "parse_docker_df",
    "get_docker_events",
]
