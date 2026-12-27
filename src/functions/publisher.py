"""Publisher Cloud Function - publishes activities to Discord."""

import logging
import time
from typing import Any

from ..db import get_activity, update_discord_message_id, update_publish_status
from ..discord_client import DiscordRateLimitError, publish_activity_to_discord

logger = logging.getLogger(__name__)

# After Discord accepts a message, recording its ID in Firestore is what stops
# the catchup from posting the activity again, so retry that write.
RECORD_MESSAGE_ATTEMPTS = 3
RECORD_MESSAGE_RETRY_DELAY_SECONDS = 1.0


def _record_message_id(activity_id: str, message_id: str) -> None:
    """Store the Discord message ID, retrying transient Firestore failures.

    Raises the last error if every attempt fails. A missing activity
    (ValueError) is not transient and is raised immediately. Either way the
    posted message ID is logged at error level, so the alert email carries it.
    """
    for attempt in range(1, RECORD_MESSAGE_ATTEMPTS + 1):
        try:
            update_discord_message_id(activity_id, message_id)
            return
        except ValueError:
            logger.error(
                f"Activity {activity_id} was posted to Discord (message ID: {message_id}) "
                "but the activity document does not exist, so the ID was not recorded"
            )
            raise
        except Exception as e:
            if attempt == RECORD_MESSAGE_ATTEMPTS:
                logger.error(
                    f"Activity {activity_id} was posted to Discord (message ID: {message_id}) "
                    f"but the ID could not be recorded after {attempt} attempts; the next "
                    f"catchup will post it again: {e}"
                )
                raise
            logger.warning(
                f"Recording message ID for {activity_id} failed (attempt {attempt}): {e}"
            )
            time.sleep(RECORD_MESSAGE_RETRY_DELAY_SECONDS)


def publisher_handler(activity_id: str | None = None) -> dict[str, Any]:
    """
    Handle a publish task - send activity to Discord.

    This function:
    1. Retrieves the activity from Firestore by ID
    2. Checks if already published (has discord_message_id)
    3. Formats and sends message to Discord
    4. Updates activity with discord_message_id

    Args:
        activity_id: Firestore document ID.

    Returns:
        Dict with:
            - status: str - "success", "skipped", or "error"
            - message_id: str (optional) - Discord message ID
            - reason: str (optional) - Reason for skipping
            - error: str (optional) - Error message if status is "error"

    Example:
        >>> result = publisher_handler(
        ...     activity_id='backcountry-ski-snoqualmie-2026-02-10'
        ... )
        >>> result['status'] in ['success', 'skipped', 'error']
        True
    """
    try:
        if not activity_id:
            return {
                "status": "error",
                "error": "Missing required parameter: activity_id",
            }

        logger.info(f"Publishing activity: {activity_id}")

        # Get activity from Firestore
        activity = get_activity(activity_id)
        if not activity:
            return {
                "status": "error",
                "error": f"Activity not found: {activity_id}",
            }

        # Check if already published
        if activity.discord_message_id:
            logger.info(
                f"Activity {activity_id} already published to Discord "
                f"(message ID: {activity.discord_message_id}), skipping"
            )
            # Update status but NOT last_publish_success (per spec: only update
            # when actually publishing)
            update_publish_status("Green", success=False)
            return {
                "status": "skipped",
                "message_id": activity.discord_message_id,
                "reason": "Activity already published to Discord",
            }

        # Publish to Discord
        message_id = publish_activity_to_discord(activity)
        logger.info(f"Published activity {activity_id} to Discord (message ID: {message_id})")

        # Update activity with message ID
        _record_message_id(activity_id, message_id)
        logger.info(f"Updated activity {activity_id} with discord_message_id: {message_id}")

        # Update bookkeeping status (with success=True since we actually published)
        update_publish_status("Green", success=True)

        return {
            "status": "success",
            "message_id": message_id,
        }

    except DiscordRateLimitError as e:
        # Still rate limited after waiting; the catchup function will retry.
        logger.warning(f"Publishing backed off: {e}")
        update_publish_status("Yellow: Backing off.")

        return {
            "status": "error",
            "error": str(e),
        }

    except Exception as e:
        logger.error(f"Error in publisher_handler: {e}", exc_info=True)

        # Update bookkeeping status
        error_message = str(e)
        update_publish_status(f"Red: {error_message}")

        return {
            "status": "error",
            "error": error_message,
        }
