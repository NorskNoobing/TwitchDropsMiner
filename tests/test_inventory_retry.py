"""Exercise Inventory retries with Twitch responses supplied in memory."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from constants import GQL_QUERIES
from exceptions import GQLException


INVENTORY_SERVICE_ERROR = {
    "errors": [{"message": "service error"}],
    "extensions": {"operationName": "Inventory"},
}
INVENTORY_SUCCESS = {"data": {"currentUser": {"inventory": {}}}}


@pytest.fixture
def gql_client(monkeypatch, webui_auth_state):
    from twitch import Twitch

    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)
    monkeypatch.setattr("utils.random.uniform", lambda *_: 1)
    response = SimpleNamespace(json=AsyncMock())
    request_context = MagicMock()
    request_context.__aenter__.return_value = response
    client = SimpleNamespace(
        _qgl_limiter=MagicMock(),
        _client_type=SimpleNamespace(USER_AGENT="fixture"),
        get_auth=AsyncMock(return_value=MagicMock()),
        request=MagicMock(return_value=request_context),
    )
    return Twitch.gql_request.__get__(client), response.json, sleep


def test_inventory_recovers_after_repeated_service_errors(gql_client):
    request, response_json, sleep = gql_client
    response_json.side_effect = [INVENTORY_SERVICE_ERROR] * 8 + [INVENTORY_SUCCESS]

    assert asyncio.run(request(GQL_QUERIES["Inventory"])) == INVENTORY_SUCCESS
    assert response_json.await_count == 9
    assert [call.args[0] for call in sleep.await_args_list] == [5, 5, 5, 8, 16, 32, 60, 60]


@pytest.mark.parametrize(
    "auth_failure",
    [
        {"error": "Unauthorized", "message": "Invalid OAuth token"},
        {"errors": [{"message": "Unauthorized"}]},
        {"errors": [{"message": "service error"}, {"message": "Unauthorized"}]},
    ],
)
def test_inventory_auth_failure_stops_retries(gql_client, auth_failure):
    request, response_json, sleep = gql_client
    response_json.side_effect = [INVENTORY_SERVICE_ERROR, auth_failure]

    with pytest.raises(GQLException, match="Unauthorized"):
        asyncio.run(request(GQL_QUERIES["Inventory"]))

    assert response_json.await_count == 2
    sleep.assert_awaited_once_with(5)


def test_other_operations_still_retry_service_error_once(gql_client):
    request, response_json, sleep = gql_client
    campaign_error = {
        "errors": [{"message": "service error"}],
        "extensions": {"operationName": "Campaigns"},
    }
    response_json.side_effect = [campaign_error, campaign_error]

    with pytest.raises(GQLException, match="service error"):
        asyncio.run(request(GQL_QUERIES["Campaigns"]))

    assert response_json.await_count == 2
    sleep.assert_awaited_once_with(5)
