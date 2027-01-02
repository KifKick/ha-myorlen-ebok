"""Data update coordinator for myORLEN eBOK."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import pdf_archive
from .api import MyOrlenClient
from .const import (
    CONF_PDF_FOLDER,
    CONF_PDF_SINCE,
    CONF_SAVE_PDF,
    CONF_UPDATE_INTERVAL,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
)
from .errors import MyOrlenAuthError, MyOrlenError
from .forecast import Forecast, forecast_reading
from .models import (
    Agreement,
    BillEstimate,
    Invoice,
    Meter,
    MonthlyUsage,
    Notice,
    Payment,
    PaymentState,
    Reading,
)
from .statistics import async_import_monthly_usage

_LOGGER = logging.getLogger(__name__)

type MyOrlenConfigEntry = ConfigEntry[MyOrlenCoordinator]


@dataclass(slots=True)
class MyOrlenData:
    """Everything fetched in one update."""

    meters: list[Meter]
    invoices: list[Invoice]
    readings: dict[str, list[Reading]] = field(default_factory=dict)
    agreements: list[Agreement] = field(default_factory=list)
    payments: list[Payment] = field(default_factory=list)
    notices: list[Notice] = field(default_factory=list)
    invoice_paid_at: dict[str, datetime] = field(default_factory=dict)
    automatic_payment: dict[str, date] = field(default_factory=dict)
    bill_estimates: dict[str, BillEstimate | None] = field(default_factory=dict)
    monthly_usage: dict[str, list[MonthlyUsage]] = field(default_factory=dict)
    # What bill_estimates were computed for.
    forecasts: dict[str, Forecast] = field(default_factory=dict)
    # When Home Assistant first saw each invoice (number -> time); None for
    # invoices that were already listed before this was tracked.
    first_seen: dict[str, datetime | None] = field(default_factory=dict)

    def meter_invoices(self, meter: Meter) -> list[Invoice]:
        """The meter's invoices, credit notes excluded, newest first."""
        return [
            i for i in self.invoices if i.meter_id_local == meter.id_local and not i.is_credit_note
        ]

    def latest_reading(self, meter: Meter) -> Reading | None:
        readings = self.readings.get(meter.number)
        return readings[0] if readings else None

    def agreement(self, meter: Meter) -> Agreement | None:
        """The meter's agreement, an active one first."""
        matching = [a for a in self.agreements if a.meter_number == meter.number]
        return next((a for a in matching if a.active), matching[0] if matching else None)


STORAGE_VERSION = 1
MAX_INVOICE_PAGES = 50


def pdf_issue_id(entry_id: str) -> str:
    """The repair issue about an unavailable folder for invoice PDFs."""
    return f"pdf_folder_{entry_id}"


def create_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """When each invoice first showed up."""
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}")


async def _parallel(*calls: Awaitable[Any]) -> list[Any]:
    """Run calls at once; when all have finished, raise the first error."""
    results = await asyncio.gather(*calls, return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException):
            raise result
    return results


class MyOrlenCoordinator(DataUpdateCoordinator[MyOrlenData]):
    """Polls eBOK; optional parts keep their last value when they fail."""

    config_entry: MyOrlenConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: MyOrlenConfigEntry, client: MyOrlenClient
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(
                hours=entry.options.get(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL)
            ),
        )
        self.client = client
        self._store = create_store(hass, entry.entry_id)
        self._stored: dict[str, Any] = {}
        self._pdf_task: asyncio.Task[None] | None = None

    async def _async_setup(self) -> None:
        self._stored = await self._store.async_load() or {}

    async def _async_update_data(self) -> MyOrlenData:
        try:
            meters, invoices = await _parallel(
                self.client.async_get_meters(), self.client.async_get_invoices()
            )
            data = MyOrlenData(meters=meters, invoices=invoices)
            await self._fetch_optional(data)
        except MyOrlenAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except MyOrlenError as err:
            raise UpdateFailed(str(err)) from err

        for meter, months in data.monthly_usage.items():
            async_import_monthly_usage(self.hass, meter, months)
        data.first_seen = self._first_seen(data.invoices)
        await self._store.async_save(self._stored)
        if self.config_entry.options.get(CONF_SAVE_PDF) and (
            self._pdf_task is None or self._pdf_task.done()
        ):
            self._pdf_task = self.config_entry.async_create_background_task(
                self.hass, self._async_save_pdfs(data.invoices), f"{DOMAIN}_save_pdfs"
            )
        return data

    async def _async_save_pdfs(self, invoices: list[Invoice]) -> None:
        """Save invoices to the folder chosen in the options; never fails the update."""
        run = self.hass.async_add_executor_job
        options = self.config_entry.options
        since = date.fromisoformat(options[CONF_PDF_SINCE])
        folder = await run(pdf_archive.available_folder, options[CONF_PDF_FOLDER])
        issue_id = pdf_issue_id(self.config_entry.entry_id)
        if folder is None:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="pdf_folder_unavailable",
                translation_placeholders={"folder": options[CONF_PDF_FOLDER]},
            )
            return
        ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        try:
            invoices = await self._async_invoices_since(invoices, since)
        except MyOrlenError as err:
            _LOGGER.warning("Unable to list older invoices (%s); will retry", err)
        saved = failed = 0
        for invoice in reversed(invoices):
            if invoice.issue_date is None or invoice.issue_date < since:
                continue
            try:
                if await run(pdf_archive.is_saved, folder, invoice.number):
                    continue
            except OSError as err:
                _LOGGER.warning("Unable to read the folder (%s); will retry", type(err).__name__)
                return
            name = pdf_archive.file_name(
                "Gaz korekta" if invoice.is_credit_note else "Gaz",
                invoice.number,
                invoice.period_start,
                invoice.period_end,
                invoice.issue_date,
            )
            try:
                content = await self.client.async_get_invoice_pdf(invoice.number)
            except MyOrlenAuthError as err:
                _LOGGER.warning("Unable to save invoice PDFs (%s); will retry", err)
                return
            except MyOrlenError as err:
                _LOGGER.debug("No PDF of an invoice: %s", err)
                failed += 1
                continue
            if await run(pdf_archive.save, folder, name, content):
                saved += 1
            else:
                failed += 1
        if saved or failed:
            level = logging.WARNING if failed else logging.INFO
            _LOGGER.log(level, "Invoice PDFs: %s saved, %s unavailable", saved, failed)

    async def _async_invoices_since(self, invoices: list[Invoice], since: date) -> list[Invoice]:
        """Read further pages of the list until the chosen date; the update reads only the first."""
        found = {invoice.number: invoice for invoice in invoices}
        for page in range(2, MAX_INVOICE_PAGES + 1):
            if any(i.issue_date and i.issue_date < since for i in found.values()):
                break
            new = [i for i in await self.client.async_get_invoices(page) if i.number not in found]
            if not new:
                break
            found.update((i.number, i) for i in new)
        _LOGGER.debug("Invoices listed: %s", len(found))
        return sorted(found.values(), key=lambda i: i.issue_date or date.min, reverse=True)

    def _first_seen(self, invoices: list[Invoice]) -> dict[str, datetime | None]:
        """Remember when each invoice first showed up; forget unlisted ones."""
        known = self._stored.get("first_seen")
        # First run: invoices already listed get no time - we don't know it.
        stamp = None if known is None else dt_util.utcnow().isoformat()
        stored = {i.number: (known or {}).get(i.number, stamp) for i in invoices}
        self._stored["first_seen"] = stored
        return {
            number: dt_util.parse_datetime(value) if value else None
            for number, value in stored.items()
        }

    async def _optional[T](self, name: str, fetch: Callable[[], Awaitable[T]], previous: T) -> T:
        """Extra data: on failure keep what the last update had."""
        try:
            return await fetch()
        except MyOrlenAuthError:
            raise
        except MyOrlenError as err:
            _LOGGER.debug("Keeping previous %s: %s", name, err)
            return previous

    def _prev(self, attr: str, empty: Any) -> Any:
        """What the last update had."""
        return getattr(self.data, attr) if self.data is not None else empty

    async def _fetch_optional(self, data: MyOrlenData) -> None:
        """Everything beyond meters and invoices, at once: eBOK is slow per call."""

        async def fetch(
            attr: str, name: str, call: Callable[[], Awaitable[Any]], empty: Any
        ) -> None:
            setattr(data, attr, await self._optional(name, call, self._prev(attr, empty)))

        client = self.client
        await _parallel(
            *(self._fetch_meter(data, meter) for meter in data.meters),
            fetch("agreements", "agreements", client.async_get_agreements, []),
            fetch("payments", "payments", client.async_get_payments, []),
            fetch("notices", "notices", client.async_get_notices, []),
            fetch("invoice_paid_at", "payment history", client.async_get_invoice_payment_dates, {}),
            # One call per invoice not paid yet - usually none or one.
            *(
                self._fetch_automatic_payment(data, invoice.number)
                for invoice in data.invoices
                if invoice.state is not PaymentState.PAID and not invoice.is_credit_note
            ),
        )

    async def _fetch_automatic_payment(self, data: MyOrlenData, invoice: str) -> None:
        when = await self._optional(
            "automatic payment date",
            lambda: self.client.async_get_automatic_payment_date(invoice),
            self._prev("automatic_payment", {}).get(invoice),
        )
        if when:
            data.automatic_payment[invoice] = when

    async def _fetch_meter(self, data: MyOrlenData, meter: Meter) -> None:
        """Readings and usage, then the bill estimate, which needs both.

        The first update leaves the estimate to async_estimate_first_bills().
        """
        number = meter.number
        data.readings[number], data.monthly_usage[number] = await _parallel(
            self._optional(
                "readings",
                lambda: self.client.async_get_readings(number),
                self._prev("readings", {}).get(number, []),
            ),
            self._optional(
                "monthly usage",
                lambda: self.client.async_get_monthly_usage(number),
                self._prev("monthly_usage", {}).get(number, []),
            ),
        )
        if self.data is not None:
            await self._estimate_bill(data, meter)

    async def async_estimate_first_bills(self) -> None:
        """The estimates the first update skipped.

        eBOK's calculator takes seconds, longer than everything else together,
        so setup does not wait for it.
        """
        data = self.data
        try:
            await _parallel(*(self._estimate_bill(data, meter) for meter in data.meters))
        except MyOrlenAuthError as err:
            # The next update hits it too and starts re-authentication.
            _LOGGER.debug("No bill estimate: %s", err)
        if self.data is data:
            self.async_update_listeners()

    async def _estimate_bill(self, data: MyOrlenData, meter: Meter) -> None:
        number = meter.number
        forecast = forecast_reading(
            data.readings[number],
            data.monthly_usage[number],
            max((i.period_end for i in data.meter_invoices(meter) if i.period_end), default=None),
            self.today,
        )
        if forecast is None:
            return
        estimate = await self._optional(
            "bill estimate",
            lambda: self.client.async_estimate_bill(number, forecast.reading),
            None,
        )
        if estimate is None:
            # Keep the previous estimate together with what it was computed for.
            estimate = self._prev("bill_estimates", {}).get(number)
            forecast = self._prev("forecasts", {}).get(number)
        data.bill_estimates[number] = estimate
        if forecast:
            data.forecasts[number] = forecast

    @property
    def today(self) -> date:
        return dt_util.now().date()
