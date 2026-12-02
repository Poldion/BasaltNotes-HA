"""Constants of the BasaltNotes integration."""

from typing import Final

DOMAIN: Final = "basaltnotes"

CONF_VAULT_ID: Final = "vault_id"
CONF_VAULT_NAME: Final = "vault_name"
CONF_INSTRUCTIONS_FOLDER: Final = "instructions_folder"
CONF_LEARNED_FOLDER: Final = "learned_folder"
CONF_MEMORY_FOLDER: Final = "memory_folder"
CONF_MEMORY_BUDGET: Final = "memory_budget"
CONF_STABLE_PROMPT: Final = "stable_prompt"
CONF_LOG_CONVERSATIONS: Final = "log_conversations"
CONF_REVIEW_ENTITY: Final = "review_entity"
CONF_EMBEDDING_URL: Final = "embedding_url"
CONF_EMBEDDING_MODEL: Final = "embedding_model"
CONF_EMBEDDING_KEY: Final = "embedding_api_key"
CONF_KEEP_ANALYSES_DAYS: Final = "keep_analyses_days"
CONF_KEEP_REPORTS_WEEKS: Final = "keep_reports_weeks"

DEFAULT_VAULT_NAME: Final = "Home Assistant Assist"
DEFAULT_MEMORY_BUDGET: Final = 600
# Same prompt for every question: all corrections, facts only through recall. Local models can then reuse what
# they computed for the previous request instead of reading the whole prompt and all tools again.
DEFAULT_STABLE_PROMPT: Final = True
DEFAULT_EMBEDDING_MODEL: Final = "embeddinggemma"
# The conversation log stays in Home Assistant; it is only used for the weekly report.
DEFAULT_LOG_CONVERSATIONS: Final = True
# The weekly report is written on this weekday (0 = Monday) at this local hour.
REVIEW_WEEKDAY: Final = 6
REVIEW_HOUR: Final = 3
# Old analyses and weekly reports are removed from the vault once a day at this local time; 0 keeps them.
DEFAULT_KEEP_ANALYSES_DAYS: Final = 30
DEFAULT_KEEP_REPORTS_WEEKS: Final = 26
CLEANUP_HOUR: Final = 4
CLEANUP_MINUTE: Final = 17

# The two LLM APIs. "basaltnotes" can be combined with others in the agent settings, but Home Assistant
# then prefixes every tool name. "basaltnotes_assist" contains the Assist tools under their usual names,
# which small local models cope with better.
LLM_API_ID: Final = "basaltnotes"
LLM_API_ASSIST_ID: Final = "basaltnotes_assist"
