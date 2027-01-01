"""API client: token handling and error mapping."""

from __future__ import annotations

import asyncio
from datetime import date
import logging
from unittest.mock import AsyncMock, MagicMock

import aiohttp
from homeassistant.helpers.aiohttp_client import async_create_clientsession
import pytest

from custom_components.myorlen_ebok.api import MyOrlenClient
from custom_components.myorlen_ebok.auth import PasswordAuth
from custom_components.myorlen_ebok.const import BASE_URL
from custom_components.myorlen_ebok.errors import (
    MyOrlenAuthError,
    MyOrlenConnectionError,
    MyOrlenReadingRejected,
)

from .conftest import load


def _client(hass, tokens: list[str]) -> tuple[MyOrlenClient, AsyncMock]:
    session = async_create_clientsession(hass, cookie_jar=aiohttp.CookieJar())
    login = PasswordAuth(session, "user@example.com", "secret")
    login.async_login = AsyncMock(side_effect=tokens)
    return MyOrlenClient(login), login.async_login


async def test_token_sent_and_reused(hass, aioclient_mock) -> None:
    aioclient_mock.get(f"{BASE_URL}/crm/get-invoices-v2", json=load("invoices"))
    client, login = _client(hass, ["T1"])
    assert len(await client.async_get_invoices()) == 6
    assert len(await client.async_get_invoices()) == 6
    assert login.await_count == 1
    assert aioclient_mock.mock_calls[0][3]["AuthToken"] == "T1"


async def test_invoice_pdf(hass, aioclient_mock) -> None:
    aioclient_mock.get(f"{BASE_URL}/crm/get-invoice-pdf", content=b"%PDF-1.7")
    client, _ = _client(hass, ["T1"])
    assert await client.async_get_invoice_pdf("P/12345678/0010/26") == b"%PDF-1.7"
    assert aioclient_mock.mock_calls[0][1].query["invoiceNumber"] == "P/12345678/0010/26"


async def test_relogin_after_401(hass, aioclient_mock) -> None:
    aioclient_mock.get(f"{BASE_URL}/crm/get-ppg-list", status=401)
    client, login = _client(hass, ["OLD", "NEW"])
    with pytest.raises(MyOrlenAuthError):
        await client.async_get_meters()
    assert login.await_count == 2


async def test_http_error(hass, aioclient_mock) -> None:
    aioclient_mock.get(f"{BASE_URL}/crm/get-agreements", status=500)
    client, _ = _client(hass, ["T1"])
    with pytest.raises(MyOrlenConnectionError):
        await client.async_get_agreements()


async def test_add_reading(hass, aioclient_mock) -> None:
    aioclient_mock.post(
        f"{BASE_URL}/crm/add-ppg-reading-v2",
        json={"Code": 0, "Reading": {"Value": 57.0, "CanBeCancelled": True}},
    )
    client, _ = _client(hass, ["T1"])
    result = await client.async_add_reading("M1", 57.0, date(2026, 11, 12))
    assert result.value == 57.0
    payload = aioclient_mock.mock_calls[0][2]
    assert payload["OsdNumber"] == "M1"
    assert payload["DateReading"] == "2026-11-12"
    assert payload["ConsentMeterReset"] is False


async def test_add_reading_rejected(hass, aioclient_mock) -> None:
    aioclient_mock.post(f"{BASE_URL}/crm/add-ppg-reading-v2", json={"Code": 1032})
    client, _ = _client(hass, ["T1"])
    with pytest.raises(MyOrlenReadingRejected) as err:
        await client.async_add_reading("M1", 57.0, date(2026, 11, 12))
    assert err.value.code == 1032


async def test_parallel_requests_share_a_login(hass, aioclient_mock) -> None:
    aioclient_mock.get(f"{BASE_URL}/crm/get-invoices-v2", json=load("invoices"))
    aioclient_mock.get(f"{BASE_URL}/crm/get-ppg-list", json=load("ppg_list"))
    client, login = _client(hass, ["T1"])
    await asyncio.gather(client.async_get_invoices(), client.async_get_meters())
    assert login.await_count == 1


async def test_parallel_requests_share_a_failed_login(hass) -> None:
    """Each request retrying a rejected password could lock the account."""
    client, login = _client(hass, [])

    async def rejected(**_: bool) -> str:
        await asyncio.sleep(0)
        raise MyOrlenAuthError("rejected")

    login.side_effect = rejected
    results = await asyncio.gather(
        client.async_get_invoices(), client.async_get_meters(), return_exceptions=True
    )
    assert [type(r) for r in results] == [MyOrlenAuthError, MyOrlenAuthError]
    assert login.await_count == 1

    # A later update does try again.
    with pytest.raises(MyOrlenAuthError):
        await client.async_get_meters()
    assert login.await_count == 2


async def test_late_401_does_not_repeat_a_failed_login(hass) -> None:
    """Both tokens expired; the second 401 arrives after the login has failed."""
    client, login = _client(hass, [])
    client._token = "OLD"
    login.side_effect = MyOrlenAuthError("rejected")
    login_failed = asyncio.Event()

    class Unauthorized:
        status = 401

        def __init__(self, wait: bool) -> None:
            self.wait = wait

        async def __aenter__(self) -> Unauthorized:
            await asyncio.sleep(0)  # as on a network: both requests are out first
            if self.wait:
                await login_failed.wait()
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

    client.auth.session = MagicMock()
    client.auth.session.request.side_effect = [Unauthorized(False), Unauthorized(True)]

    async def first() -> None:
        try:
            await client.async_get_meters()
        finally:
            login_failed.set()

    results = await asyncio.gather(first(), client.async_get_invoices(), return_exceptions=True)
    assert [type(r) for r in results] == [MyOrlenAuthError, MyOrlenAuthError]
    assert login.await_count == 1


async def test_request_times_logged_without_parameters(hass, aioclient_mock, caplog) -> None:
    caplog.set_level(logging.DEBUG, logger="custom_components.myorlen_ebok")
    aioclient_mock.get(f"{BASE_URL}/crm/get-all-ppg-readings-for-meter", json=load("readings"))
    client, _ = _client(hass, ["T1"])
    await client.async_get_readings("8018000000000000000001")
    messages = [r.getMessage() for r in caplog.records if r.name.endswith("myorlen_ebok.api")]
    assert messages[0].startswith("Login took ")
    assert messages[1].startswith("GET /crm/get-all-ppg-readings-for-meter took ")
    assert "8018000000000000000001" not in "".join(messages)
