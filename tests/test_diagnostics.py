"""Diagnostics must be safe to attach to a public issue."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.myorlen_ebok.diagnostics import async_get_config_entry_diagnostics


async def test_no_personal_data(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_client: MagicMock
) -> None:
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    data = config_entry.runtime_data.data
    assert data.first_seen and data.notices  # otherwise the check below proves little

    diagnostics = await async_get_config_entry_diagnostics(hass, config_entry)
    text = json.dumps(diagnostics, default=str, ensure_ascii=False)

    private = {config_entry.data["username"], config_entry.data["password"]}
    for meter in data.meters:
        private |= {meter.number, meter.id_local, meter.agreement_number}
    for invoice in data.invoices:
        private |= {invoice.number, invoice.meter_id_local, invoice.bank_account}
    for agreement in data.agreements:
        private |= {agreement.number, agreement.meter_number}
    private |= {payment.document for payment in data.payments}
    for notice in data.notices:
        private |= {notice.title, notice.message}
    assert [value for value in private if value and value in text] == []

    # Still useful: amounts, readings and states are there.
    assert diagnostics["data"]["meters"][0]["reading_value"] == 56.0
    assert len(diagnostics["data"]["first_seen"]) == len(data.first_seen)
