"""Tests for create_activity's optional transaction argument.

create_activity is an idempotent overwrite (``set``), so it neither reads the
document nor raises when the document already exists.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest

from src.db.activities import create_activity
from src.models import Activity, Leader, Place


@pytest.fixture
def mock_db() -> Iterator[MagicMock]:
    with patch("src.db.activities.get_firestore_client") as mock_get_client:
        db = MagicMock()
        mock_get_client.return_value = db
        yield db


@pytest.fixture
def activity() -> Activity:
    return Activity(
        activity_permalink="http://activity",
        title="Test Activity",
        description="Desc",
        difficulty_rating=["M1"],
        activity_date=datetime.now(UTC),
        leader=Leader(leader_permalink="http://leader", name="Leader"),
        place=Place(place_permalink="http://place", name="Place"),
        activity_type="Skiing",
    )


def test_create_activity_with_transaction_sets_via_transaction(
    mock_db: MagicMock, activity: Activity
) -> None:
    doc_ref = mock_db.collection.return_value.document.return_value
    transaction = MagicMock()

    create_activity(activity, transaction=transaction)

    transaction.set.assert_called_once()
    assert transaction.set.call_args.args[0] is doc_ref
    doc_ref.set.assert_not_called()


def test_create_activity_without_transaction_sets_directly(
    mock_db: MagicMock, activity: Activity
) -> None:
    doc_ref = mock_db.collection.return_value.document.return_value

    result = create_activity(activity)

    doc_ref.set.assert_called_once()
    assert result is doc_ref


def test_create_activity_overwrites_existing_document(
    mock_db: MagicMock, activity: Activity
) -> None:
    doc_ref = mock_db.collection.return_value.document.return_value
    doc_ref.get.return_value.exists = True
    transaction = MagicMock()

    create_activity(activity, transaction=transaction)

    transaction.set.assert_called_once()
    doc_ref.get.assert_not_called()
