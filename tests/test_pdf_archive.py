"""Saving invoice PDFs to a folder."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
import errno
from pathlib import Path
from unittest.mock import MagicMock

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.myorlen_ebok import pdf_archive
from custom_components.myorlen_ebok.const import (
    CONF_PDF_FOLDER,
    CONF_PDF_SINCE,
    CONF_SAVE_PDF,
    DOMAIN,
)
from custom_components.myorlen_ebok.errors import MyOrlenConnectionError

PDF = b"%PDF-1.7 test"


@pytest.fixture(autouse=True)
def _today(freezer) -> None:
    freezer.move_to("2026-11-12T12:00:00+01:00")


async def _setup(
    hass: HomeAssistant, entry: MockConfigEntry, folder: Path, since: str = "2026-09-01"
) -> None:
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry,
        options={CONF_SAVE_PDF: True, CONF_PDF_FOLDER: str(folder), CONF_PDF_SINCE: since},
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED


def _names(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.iterdir())


async def test_off_by_default(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_client: MagicMock
) -> None:
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    mock_client.async_get_invoice_pdf.assert_not_called()


async def test_new_invoices_are_saved_once(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_client: MagicMock, tmp_path: Path
) -> None:
    mock_client.async_get_invoice_pdf.return_value = PDF
    # Saved by hand under another name: the number is enough to skip it.
    (tmp_path / "september P_12345678_0009_26.pdf").write_bytes(b"mine")
    await _setup(hass, config_entry, tmp_path)
    expected = [
        "2026-08 (28.07-31.08) Gaz P_12345678_0008_26.pdf",
        "2026-10 Gaz P_12345678_0010_26.pdf",
        "september P_12345678_0009_26.pdf",
    ]
    assert _names(tmp_path) == expected
    assert (tmp_path / expected[1]).read_bytes() == PDF
    assert (tmp_path / expected[2]).read_bytes() == b"mine"
    assert mock_client.async_get_invoice_pdf.await_count == 2

    await config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert mock_client.async_get_invoice_pdf.await_count == 2


async def test_older_pages_are_read_until_the_chosen_date(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_client: MagicMock, tmp_path: Path
) -> None:
    first = mock_client.async_get_invoices.return_value
    older = [
        replace(first[0], number=f"P/12345678/000{n}/25", issue_date=date(2025, n, 2))
        for n in (9, 8)
    ]
    pages = {1: first, 2: older}
    mock_client.async_get_invoices.side_effect = lambda page=1: pages.get(page, [])
    mock_client.async_get_invoice_pdf.return_value = PDF
    await _setup(hass, config_entry, tmp_path, "2025-09-01")
    saved = {call.args[0] for call in mock_client.async_get_invoice_pdf.await_args_list}
    assert saved == {*(i.number for i in first), "P/12345678/0009/25"}


async def test_missing_folder_creates_an_issue(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_client: MagicMock, tmp_path: Path
) -> None:
    mock_client.async_get_invoice_pdf.return_value = PDF
    folder = tmp_path / "nas"
    await _setup(hass, config_entry, folder)
    issue = f"pdf_folder_{config_entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue)
    # An unmounted share must not be replaced by a local folder.
    assert not folder.exists()

    folder.mkdir()
    await config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue) is None
    assert len(_names(folder)) == 3


async def test_read_only_folder_creates_an_issue(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_client: MagicMock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def read_only(**_kwargs) -> None:
        raise OSError(errno.EROFS, "Read-only file system")

    monkeypatch.setattr(pdf_archive, "TemporaryFile", read_only)
    await _setup(hass, config_entry, tmp_path)
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"pdf_folder_{config_entry.entry_id}")
    mock_client.async_get_invoice_pdf.assert_not_called()


def test_save_survives_a_share_lost_while_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def lost(self: Path, *_args, **_kwargs) -> None:
        raise OSError(errno.EROFS, "Read-only file system", str(self))

    monkeypatch.setattr(Path, "write_bytes", lost)
    monkeypatch.setattr(Path, "unlink", lost)
    assert pdf_archive.save(tmp_path, "Gaz.pdf", PDF) is False


@pytest.mark.parametrize("remove", [False, True])
async def test_issue_goes_away_with_the_option_or_the_entry(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_client: MagicMock,
    tmp_path: Path,
    remove: bool,
) -> None:
    await _setup(hass, config_entry, tmp_path / "nas")
    issue = f"pdf_folder_{config_entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue)
    if remove:
        await hass.config_entries.async_remove(config_entry.entry_id)
    else:
        hass.config_entries.async_update_entry(config_entry, options={CONF_SAVE_PDF: False})
        await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue) is None


@pytest.mark.parametrize(
    "answer", [{"side_effect": MyOrlenConnectionError}, {"return_value": b"<html>"}]
)
async def test_no_pdf_keeps_entities_and_hides_numbers(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_client: MagicMock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    answer: dict,
) -> None:
    mock_client.async_get_invoice_pdf.configure_mock(**answer)
    await _setup(hass, config_entry, tmp_path)
    assert _names(tmp_path) == []
    assert hass.states.get("sensor.myorlen_1000001_odczyt").state == "56.0"
    logged = [r.getMessage() for r in caplog.records if r.name.startswith("custom_components")]
    assert any("0 saved, 3 unavailable" in message for message in logged)
    assert not any("12345678" in message for message in logged)


def test_similar_numbers_are_different_invoices(tmp_path: Path) -> None:
    (tmp_path / "Gaz P_12345678_0010_26.pdf").touch()
    assert pdf_archive.is_saved(tmp_path, "P/12345678/0010/26")
    assert not pdf_archive.is_saved(tmp_path, "P/12345678/0010/2")
    assert not pdf_archive.is_saved(tmp_path, "P/12345678/0011/26")


def test_folder_list_skips_hidden_folders(tmp_path: Path) -> None:
    for name in ("nas/gas", ".cache", "@eaDir"):
        (tmp_path / name).mkdir(parents=True)
    assert pdf_archive.list_folders([str(tmp_path)]) == [
        str(tmp_path / "nas"),
        str(tmp_path / "nas" / "gas"),
    ]
