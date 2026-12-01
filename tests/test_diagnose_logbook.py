"""The logbook query and the automation check against Home Assistant's real recorder and automation code."""

from pathlib import Path

import pytest
from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

from custom_components.basaltnotes.diagnose import _automation_material, async_what_happened, find_related
from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.setup import async_setup_component


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    """The recorder has to be set up before Home Assistant itself (overrides conftest)."""


@pytest.fixture(autouse=True)
async def core_components(recorder_mock, hass):
    """Set up what the conversation integration expects (overrides conftest, after the recorder)."""
    assert await async_setup_component(hass, "homeassistant", {})


async def test_what_happened_reads_the_logbook_with_the_cause(recorder_mock, hass):
    hass.config.language = "de"
    assert await async_setup_component(hass, "logbook", {})
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "id": "bewegung",
                "alias": "Bewegungslicht",
                "triggers": [{"trigger": "event", "event_type": "test_bewegung"}],
                "actions": [
                    {"action": "input_boolean.turn_on", "target": {"entity_id": "input_boolean.licht"}}
                ],
            }
        },
    )
    assert await async_setup_component(
        hass, "input_boolean", {"input_boolean": {"licht": {"name": "Bettlicht"}}}
    )
    await hass.async_block_till_done()
    async_expose_entity(hass, "conversation", "input_boolean.licht", True)

    hass.bus.async_fire("test_bewegung")
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)

    result = await async_what_happened(hass, "Bettlicht", 24, None)

    assert result["devices"] == ["input_boolean.licht"]
    assert any("Bettlicht: on" in line and "Bewegungslicht" in line for line in result["events"]), result

    material = await _automation_material(hass, ["input_boolean.licht"], [])
    assert any("automation.bewegungslicht" in line for line in material), material


BLUEPRINT = """
blueprint:
  name: Testlicht
  domain: automation
  input:
    sensor:
      name: Bewegungsmelder
    bypass_stop:
      name: Bypass – Licht bleibt
      description: Solange dieser Schalter an ist, ändert die Automation das Licht nicht.
      default: []
triggers:
  - trigger: state
    entity_id: !input sensor
    to: "on"
actions:
  - action: input_boolean.turn_on
    target:
      entity_id: input_boolean.licht
"""


async def test_blueprint_inputs_are_checked(hass):
    path = Path(hass.config.path("blueprints/automation/test/testlicht.yaml"))
    await hass.async_add_executor_job(
        lambda: (path.parent.mkdir(parents=True, exist_ok=True), path.write_text(BLUEPRINT))
    )
    assert await async_setup_component(
        hass, "input_boolean", {"input_boolean": {"licht": {"name": "Bettlicht"}}}
    )
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "id": "bp",
                "alias": "Bewegungslicht",
                "use_blueprint": {
                    "path": "test/testlicht.yaml",
                    "input": {
                        "sensor": "binary_sensor.bewegung",
                        "bypass_stop": ["input_boolean.bett"],
                        "veraltet": "x",
                    },
                },
            }
        },
    )
    await hass.async_block_till_done()

    material = "\n".join(await _automation_material(hass, ["input_boolean.licht"], []))

    assert "use_blueprint" in material
    assert "veraltet" in material.split("nicht kennt")[-1]
    assert "bypass_stop: Bypass – Licht bleibt – Solange dieser Schalter an ist" in material


async def test_routines_are_found_by_the_words_of_the_question(hass):
    hass.config.language = "de"
    assert await async_setup_component(hass, "input_boolean", {"input_boolean": {"bett": {"name": "Bett"}}})
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "id": "gn",
                "alias": "Sprachbefehl Gute Nacht",
                "triggers": [{"trigger": "event", "event_type": "gute_nacht"}],
                "actions": [{"action": "script.turn_on", "target": {"entity_id": "script.wecker_stellen"}}],
            }
        },
    )
    assert await async_setup_component(
        hass,
        "script",
        {"script": {"wecker_stellen": {"alias": "Wecker stellen", "sequence": [{"delay": 0}]}}},
    )
    await hass.async_block_till_done()

    related = find_related(hass, "Wie wird beim Gute-Nacht-Befehl die Uhrzeit des Weckers eingestellt?")
    assert related[0] == "automation.sprachbefehl_gute_nacht"
    assert "script.wecker_stellen" in related

    material = "\n".join(await _automation_material(hass, [], [], related))
    assert '"alias": "Sprachbefehl Gute Nacht"' in material
    assert "script.wecker_stellen:" in material
