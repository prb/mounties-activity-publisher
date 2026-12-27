"""Activity collection operations."""

import os
from datetime import datetime, timedelta

from google.cloud.firestore_v1 import DocumentReference, Transaction

from ..models import Activity
from .firestore_client import get_firestore_client
from .leaders import get_leader
from .places import get_place

COLLECTION_NAME = "activities"

# Activities are deleted by a Firestore TTL policy on `expire_at` (see the Pulumi
# program), this many days after the activity date.
ACTIVITY_RETENTION_DAYS = int(os.environ.get("ACTIVITY_RETENTION_DAYS", "365"))


def compute_expire_at(activity_date: datetime) -> datetime:
    """Return the time at which an activity document expires (TTL deletion).

    Example:
        >>> from datetime import timezone
        >>> compute_expire_at(datetime(2026, 2, 10, tzinfo=timezone.utc)).year
        2027
    """
    return activity_date + timedelta(days=ACTIVITY_RETENTION_DAYS)


def create_activity(
    activity: Activity, transaction: Transaction | None = None
) -> DocumentReference:
    """
    Create or update an activity document in Firestore.

    This function is idempotent - calling it multiple times with the same
    activity will simply overwrite the document with the same data.

    Note: This assumes leader and place documents already exist.

    Args:
        activity: Activity object to store
        transaction: Optional Firestore transaction to use (deprecated, kept for compatibility)

    Returns:
        DocumentReference for the created/updated activity
    """
    db = get_firestore_client()
    doc_id = activity.document_id
    doc_ref = db.collection(COLLECTION_NAME).document(doc_id)

    # Create references to leader and (optionally) place. Single-pass listing
    # activities have no linkable place, only a plain-text place_name.
    leader_ref = db.collection("leaders").document(activity.leader.document_id)
    place_ref = (
        db.collection("places").document(activity.place.document_id)
        if activity.place is not None
        else None
    )

    # Build data dict
    # Note: discord_message_id is kept even when None so we can query for unpublished activities
    data = {
        "activity_permalink": activity.activity_permalink,
        "title": activity.title,
        "description": activity.description,
        "difficulty_rating": activity.difficulty_rating,
        "activity_date": activity.activity_date,
        "leader_ref": leader_ref,
        "place_ref": place_ref,
        "place_name": activity.place_name,
        "activity_type": activity.activity_type,
        "branch": activity.branch,
        "discord_message_id": activity.discord_message_id,  # Always include, even if None
        "expire_at": compute_expire_at(activity.activity_date),
    }
    # Remove other keys with None values (but keep discord_message_id)
    data = {k: v for k, v in data.items() if k == "discord_message_id" or v is not None}

    # Idempotent set - will create or overwrite
    if transaction:
        transaction.set(doc_ref, data)
    else:
        doc_ref.set(data)

    return doc_ref


def update_activity(activity: Activity) -> DocumentReference:
    """
    Update an existing activity document in Firestore.

    Args:
        activity: Activity object with updated data

    Returns:
        DocumentReference for the updated activity

    Raises:
        ValueError: If activity doesn't exist

    Example:
        >>> activity.description = "Updated description"
        >>> ref = update_activity(activity)
    """
    db = get_firestore_client()
    doc_id = activity.document_id

    # Check if exists
    if not activity_exists(doc_id):
        raise ValueError(f"Activity {doc_id} does not exist")

    # Create references to leader and (optionally) place.
    leader_ref = db.collection("leaders").document(activity.leader.document_id)
    place_ref = (
        db.collection("places").document(activity.place.document_id)
        if activity.place is not None
        else None
    )

    doc_ref = db.collection(COLLECTION_NAME).document(doc_id)

    # Build data dict and omit None values
    data = {
        "activity_permalink": activity.activity_permalink,
        "title": activity.title,
        "description": activity.description,
        "difficulty_rating": activity.difficulty_rating,
        "activity_date": activity.activity_date,
        "leader_ref": leader_ref,
        "place_ref": place_ref,
        "place_name": activity.place_name,
        "activity_type": activity.activity_type,
        "branch": activity.branch,
        "discord_message_id": activity.discord_message_id,
        "expire_at": compute_expire_at(activity.activity_date),
    }
    # Remove keys with None values
    data = {k: v for k, v in data.items() if v is not None}

    doc_ref.set(data)

    return doc_ref


def get_activity(document_id: str) -> Activity | None:
    """
    Get an activity by document ID, including referenced leader and place.

    Args:
        document_id: The document ID (e.g., 'backcountry-ski-snoqualmie-2026-02-10')

    Returns:
        Activity object if found (with leader and place populated), None otherwise

    Example:
        >>> activity = get_activity('backcountry-ski-snoqualmie-2026-02-10')
        >>> activity.leader.name if activity else None
        'Randy Oakley'
    """
    db = get_firestore_client()
    doc_ref = db.collection(COLLECTION_NAME).document(document_id)
    doc = doc_ref.get()

    if not doc.exists:
        return None

    data = doc.to_dict()
    if data is None:
        return None

    # Fetch referenced leader (required).
    leader_ref = data["leader_ref"]
    leader = get_leader(leader_ref.id)
    if not leader:
        # Referenced document missing - should not happen
        raise ValueError(f"Activity {document_id} has missing leader reference")

    # Place is optional: single-pass listing activities have no place_ref, only
    # a plain-text place_name.
    place = None
    place_ref = data.get("place_ref")
    if place_ref is not None:
        place = get_place(place_ref.id)
        if not place:
            # Referenced document missing - should not happen
            raise ValueError(f"Activity {document_id} has missing place reference")

    return Activity(
        activity_permalink=data["activity_permalink"],
        title=data["title"],
        description=data["description"],
        difficulty_rating=data["difficulty_rating"],
        activity_date=data["activity_date"],
        leader=leader,
        place=place,
        place_name=data.get("place_name"),
        activity_type=data.get("activity_type"),
        branch=data.get("branch"),
        discord_message_id=data.get("discord_message_id"),
    )


def activity_exists(document_id: str) -> bool:
    """
    Check if an activity document exists.

    Args:
        document_id: The document ID to check

    Returns:
        True if activity exists, False otherwise

    Example:
        >>> activity_exists('backcountry-ski-snoqualmie-2026-02-10')
        True
    """
    db = get_firestore_client()
    doc_ref = db.collection(COLLECTION_NAME).document(document_id)
    return bool(doc_ref.get().exists)


def update_discord_message_id(document_id: str, message_id: str) -> None:
    """
    Update the discord_message_id field for an activity.

    Args:
        document_id: The activity document ID
        message_id: The Discord message ID

    Raises:
        ValueError: If activity doesn't exist

    Example:
        >>> update_discord_message_id('backcountry-ski-snoqualmie-2026-02-10', '1234567890')
    """
    db = get_firestore_client()
    doc_ref = db.collection(COLLECTION_NAME).document(document_id)

    if not doc_ref.get().exists:
        raise ValueError(f"Activity {document_id} does not exist")

    doc_ref.update({"discord_message_id": message_id})


def get_unpublished_activity_ids() -> list[str]:
    """
    Get document IDs of all activities that haven't been published to Discord yet.

    Returns:
        List of activity document IDs that don't have a discord_message_id

    Example:
        >>> activity_ids = get_unpublished_activity_ids()
        >>> len(activity_ids)
        3
    """
    db = get_firestore_client()

    # Query for activities where discord_message_id field doesn't exist or is null
    query = db.collection(COLLECTION_NAME).where(
        field_path="discord_message_id", op_string="==", value=None
    )

    docs = query.stream()

    return [doc.id for doc in docs]
