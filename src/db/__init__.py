"""Firestore database operations."""

from .activities import (
    activity_exists,
    create_activity,
    get_activity,
    get_unpublished_activity_ids,
    update_activity,
    update_discord_message_id,
)
from .bookkeeping import (
    update_publish_status,
    update_scrape_status,
    update_search_status,
)
from .firestore_client import get_firestore_client, get_transaction, initialize_firebase
from .leaders import create_or_update_leader, get_leader, leader_exists
from .places import create_or_update_place, get_place, place_exists

__all__ = [
    "activity_exists",
    # Activities
    "create_activity",
    # Leaders
    "create_or_update_leader",
    # Places
    "create_or_update_place",
    "get_activity",
    # Client
    "get_firestore_client",
    "get_leader",
    "get_place",
    "get_transaction",
    "get_unpublished_activity_ids",
    "initialize_firebase",
    "leader_exists",
    "place_exists",
    "update_activity",
    "update_discord_message_id",
    "update_publish_status",
    "update_scrape_status",
    # Bookkeeping
    "update_search_status",
]
