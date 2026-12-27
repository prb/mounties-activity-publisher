"""Cloud Functions entry points for deployment.

This module provides HTTP endpoints for Google Cloud Functions (Gen 2).
Each function is triggered by Cloud Tasks or Cloud Scheduler.
"""

import logging
from typing import Any

import functions_framework

# Configure logging
import google.cloud.logging
from flask import Request

from src.db import initialize_firebase
from src.functions import (
    drain_queues_handler,
    pause_processing_handler,
    publisher_handler,
    publishing_catchup_handler,
    resume_processing_handler,
    scraper_handler,
    searcher_handler,
)

try:
    client = google.cloud.logging.Client()
    client.setup_logging()
except Exception:
    # Fallback for local development or if credentials missing
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )

logger = logging.getLogger(__name__)

# Initialize Firebase once at module load time
# This will use Application Default Credentials in production
logger.info("Initializing Firebase...")
initialize_firebase(use_emulator=False)
logger.info("Firebase initialized")


@functions_framework.http
def searcher(request: Request) -> dict[str, Any]:
    """
    Searcher Cloud Function - processes search results and enqueues scraper tasks.

    Triggered by: Cloud Scheduler (initial trigger) or Cloud Tasks (pagination)

    Expected JSON payload:
    {
        "start_index": 0,
        "activity_type": "Backcountry Skiing"
    }

    Returns:
    {
        "status": "success",
        "activities_found": 14,
        "has_next_page": false
    }
    """
    logger.info("=== Searcher function invoked ===")
    request_json = request.get_json(silent=True) or {}
    logger.info(f"Request payload: {request_json}")

    # Extract parameters and call handler
    start_index = request_json.get("start_index", 0)
    activity_type = request_json.get("activity_type", "Backcountry Skiing")
    result = searcher_handler(start_index=start_index, activity_type=activity_type)

    logger.info(f"Searcher result: {result}")
    logger.info("=== Searcher function completed ===")
    return result


@functions_framework.http
def scraper(request: Request) -> dict[str, Any]:
    """
    Detail Scraper Cloud Function - fetches activity details and stores in Firestore.

    Triggered by: Cloud Tasks (from searcher function)

    Expected JSON payload:
    {
        "activity_url": "https://www.mountaineers.org/activities/activities/..."
    }

    Returns:
    {
        "status": "success",
        "activity_id": "backcountry-ski-..."
    }
    """
    logger.info("=== Scraper function invoked ===")
    request_json = request.get_json(silent=True) or {}
    logger.info(f"Request payload: {request_json}")

    # Extract parameter and call handler
    activity_url = request_json.get("activity_url")
    result = scraper_handler(activity_url=activity_url)

    logger.info(f"Scraper result: {result}")
    logger.info("=== Scraper function completed ===")
    return result


@functions_framework.http
def publisher(request: Request) -> dict[str, Any]:
    """
    Publisher Cloud Function - publishes activities to Discord.

    Triggered by: Cloud Tasks (from scraper function)

    Expected JSON payload:
    {
        "activity_id": "backcountry-ski-..."
    }

    Returns:
    {
        "status": "success",
        "message_id": "1234567890"
    }
    """
    logger.info("=== Publisher function invoked ===")
    request_json = request.get_json(silent=True) or {}
    logger.info(f"Request payload: {request_json}")

    # Extract parameter and call handler
    activity_id = request_json.get("activity_id")
    result = publisher_handler(activity_id=activity_id)

    logger.info(f"Publisher result: {result}")
    logger.info("=== Publisher function completed ===")
    return result


@functions_framework.http
def publishing_catchup(request: Request) -> dict[str, Any]:
    """
    Publishing Catchup Cloud Function - retries failed/missed publications.

    Triggered by: Cloud Scheduler (periodic cleanup)

    Expected JSON payload: {} (no parameters required)

    Returns:
    {
        "status": "success",
        "activities_found": 5,
        "tasks_enqueued": 5
    }
    """
    logger.info("=== Publishing Catchup function invoked ===")
    # No parameters needed, just call the handler
    result = publishing_catchup_handler()

    logger.info(f"Publishing Catchup result: {result}")
    logger.info("=== Publishing Catchup function completed ===")
    return result


@functions_framework.http
def pause_processing(request: Request) -> dict[str, Any]:
    """
    Pause Processing Cloud Function - disables searcher and scraper.

    Triggered by: Manual invocation (admin operation)

    Expected JSON payload: {} (no parameters required)

    Returns:
    {
        "status": "success",
        "message": "Processing has been paused"
    }
    """
    logger.info("=== Pause Processing function invoked ===")
    result = pause_processing_handler()

    logger.info(f"Pause Processing result: {result}")
    logger.info("=== Pause Processing function completed ===")
    return result


@functions_framework.http
def resume_processing(request: Request) -> dict[str, Any]:
    """
    Resume Processing Cloud Function - enables searcher and scraper.

    Triggered by: Manual invocation (admin operation)

    Expected JSON payload: {} (no parameters required)

    Returns:
    {
        "status": "success",
        "message": "Processing has been resumed"
    }
    """
    logger.info("=== Resume Processing function invoked ===")
    result = resume_processing_handler()

    logger.info(f"Resume Processing result: {result}")
    logger.info("=== Resume Processing function completed ===")
    return result


@functions_framework.http
def drain_queues(request: Request) -> dict[str, Any]:
    """
    Drain Queues Cloud Function - purges all tasks from search and scrape queues.

    Triggered by: Manual invocation (admin operation)

    Expected JSON payload: {} (no parameters required)

    Returns:
    {
        "status": "success",
        "message": "Successfully drained search-queue and scrape-queue",
        "search_queue_drained": true,
        "scrape_queue_drained": true
    }
    """
    logger.info("=== Drain Queues function invoked ===")
    result = drain_queues_handler()

    logger.info(f"Drain Queues result: {result}")
    logger.info("=== Drain Queues function completed ===")
    return result
