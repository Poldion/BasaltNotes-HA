"""BasaltNotes: instructions and memory of Assist, kept in a vault."""

from __future__ import annotations

from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_TOKEN, CONF_URL, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import BasaltAuthError, BasaltClient, BasaltError
from .const import (
    CONF_EMBEDDING_KEY,
    CONF_EMBEDDING_MODEL,
    CONF_EMBEDDING_URL,
    CONF_INSTRUCTIONS_FOLDER,
    CONF_KEEP_ANALYSES_DAYS,
    CONF_KEEP_REPORTS_WEEKS,
    CONF_LEARNED_FOLDER,
    CONF_LOG_CONVERSATIONS,
    CONF_MEMORY_BUDGET,
    CONF_MEMORY_FOLDER,
    CONF_REVIEW_ENTITY,
    CONF_STABLE_PROMPT,
    CONF_VAULT_ID,
    CLEANUP_HOUR,
    CLEANUP_MINUTE,
    DEFAULT_EMBEDDING_MODEL,
    DEFAULT_KEEP_ANALYSES_DAYS,
    DEFAULT_KEEP_REPORTS_WEEKS,
    DEFAULT_LOG_CONVERSATIONS,
    DEFAULT_MEMORY_BUDGET,
    DEFAULT_STABLE_PROMPT,
    DOMAIN,
    REVIEW_HOUR,
    REVIEW_WEEKDAY,
)
from .cleanup import async_cleanup
from .conversation_log import ConversationLog
from .diagnose import Analyst
from .embeddings import Embedder
from .learning import Learner, ReportStore
from .llm_api import async_register_apis
from .review import async_create_report
from .vault import AssistVault

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.BUTTON, Platform.SENSOR]
UPDATE_INTERVAL = timedelta(minutes=5)

type BasaltConfigEntry = ConfigEntry[DataUpdateCoordinator[None]]


async def async_setup_entry(hass: HomeAssistant, entry: BasaltConfigEntry) -> bool:
    """Connect to the vault and offer the LLM APIs."""
    session = async_get_clientsession(hass)
    client = BasaltClient(session, entry.data[CONF_URL], entry.data[CONF_TOKEN])
    embedder = None
    if url := entry.options.get(CONF_EMBEDDING_URL):
        embedder = Embedder(
            session,
            url,
            entry.options.get(CONF_EMBEDDING_MODEL) or DEFAULT_EMBEDDING_MODEL,
            entry.options.get(CONF_EMBEDDING_KEY) or None,
        )
    vault = AssistVault(
        hass,
        client,
        entry.entry_id,
        vault_id=entry.data[CONF_VAULT_ID],
        instructions_folder=entry.data[CONF_INSTRUCTIONS_FOLDER],
        learned_folder=entry.data[CONF_LEARNED_FOLDER],
        memory_folder=entry.data[CONF_MEMORY_FOLDER],
        memory_budget=entry.options.get(CONF_MEMORY_BUDGET, DEFAULT_MEMORY_BUDGET),
        language=hass.config.language,
        embedder=embedder,
        stable_prompt=entry.options.get(CONF_STABLE_PROMPT, DEFAULT_STABLE_PROMPT),
    )
    await vault.async_load()

    # With a copy from the last run the assistant keeps working while the server is down
    try:
        await vault.async_refresh()
    except BasaltAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except BasaltError as err:
        if not vault.notes:
            raise ConfigEntryNotReady(str(err)) from err
        _LOGGER.warning("BasaltNotes not reachable, using the last known copy: %s", err)

    reports = ReportStore(hass, entry.entry_id)
    await reports.async_load()

    async def _async_update() -> None:
        try:
            await vault.async_refresh()
            if reports.reports:
                try:
                    await Learner(hass, vault, reports).async_process()
                except BasaltError:
                    raise
                except Exception:
                    _LOGGER.exception("Could not act on ticked boxes in the weekly reports")
        except BasaltAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except BasaltError as err:
            raise UpdateFailed(str(err)) from err

    coordinator: DataUpdateCoordinator[None] = DataUpdateCoordinator(
        hass,
        _LOGGER,
        config_entry=entry,
        name=DOMAIN,
        update_method=_async_update,
        update_interval=UPDATE_INTERVAL,
    )
    coordinator.vault = vault
    coordinator.log = None
    coordinator.review_entity = entry.options.get(CONF_REVIEW_ENTITY) or None
    coordinator.reports = reports
    vault.analyst = Analyst(hass, vault, coordinator.review_entity, entry.data[CONF_URL])
    await coordinator.async_refresh()
    entry.runtime_data = coordinator

    if entry.options.get(CONF_LOG_CONVERSATIONS, DEFAULT_LOG_CONVERSATIONS):
        log = ConversationLog(hass, entry.entry_id)
        await log.async_start()
        coordinator.log = log
        vault.analyst.log = log
        entry.async_on_unload(log.async_stop)

        if coordinator.review_entity:

            @callback
            def _weekly(now) -> None:
                if now.weekday() == REVIEW_WEEKDAY:
                    entry.async_create_background_task(
                        hass, async_report(hass, entry), "basaltnotes_weekly_report"
                    )

            entry.async_on_unload(
                async_track_time_change(hass, _weekly, hour=REVIEW_HOUR, minute=0, second=0)
            )

    for unregister in async_register_apis(hass, vault):
        entry.async_on_unload(unregister)
    @callback
    def _daily_cleanup(now) -> None:
        entry.async_create_background_task(
            hass,
            async_cleanup(
                hass,
                vault,
                reports,
                int(entry.options.get(CONF_KEEP_ANALYSES_DAYS, DEFAULT_KEEP_ANALYSES_DAYS)),
                int(entry.options.get(CONF_KEEP_REPORTS_WEEKS, DEFAULT_KEEP_REPORTS_WEEKS)),
            ),
            "basaltnotes_cleanup",
        )

    entry.async_on_unload(
        async_track_time_change(hass, _daily_cleanup, hour=CLEANUP_HOUR, minute=CLEANUP_MINUTE, second=0)
    )
    entry.async_on_unload(entry.add_update_listener(_async_options_changed))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_report(hass: HomeAssistant, entry: BasaltConfigEntry) -> str | None:
    """Write the weekly report now; return its title, or None if it is not set up or failed."""
    coordinator = entry.runtime_data
    if coordinator.log is None or not coordinator.review_entity:
        return None
    try:
        return await async_create_report(
            hass,
            coordinator.vault,
            coordinator.log,
            coordinator.review_entity,
            entry.data[CONF_URL],
            coordinator.reports,
        )
    except Exception:
        _LOGGER.exception("Could not write the weekly report")
        return None


async def _async_options_changed(hass: HomeAssistant, entry: BasaltConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: BasaltConfigEntry) -> bool:
    """Unload the integration."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
