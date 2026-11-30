"""The log with Home Assistant's real chat log."""

from custom_components.basaltnotes.conversation_log import ConversationLog
from homeassistant.components.conversation import ConversationInput
from homeassistant.components.conversation.chat_log import AssistantContent, async_get_chat_log
from homeassistant.core import Context
from homeassistant.helpers import chat_session


async def test_log_follows_the_real_chat_log(hass):
    log = ConversationLog(hass, "test")
    await log.async_start()
    user_input = ConversationInput(
        text="Wie spät ist es?",
        context=Context(),
        conversation_id=None,
        device_id=None,
        satellite_id=None,
        language="de",
        agent_id="conversation.glados",
    )
    with (
        chat_session.async_get_chat_session(hass) as session,
        async_get_chat_log(hass, session, user_input) as chat_log,
    ):
        chat_log.async_add_assistant_content_without_tools(
            AssistantContent(agent_id="conversation.glados", content="Zwölf Uhr.")
        )

    assert [t.answer for t in log.turns] == ["Zwölf Uhr."]
