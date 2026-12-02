"""Lookup stage: answer questions about what the house did, from recorded history.

Read-only. The chat tools (llm_api.py) call these, and so can a second
opinion that is a conversation agent. Each node takes plain inputs and
returns a small dict the model can quote:

* which_entity.py: a name or entity id -> the entity House Watch may look up.
* history.py:      one entity over the last hours -> lowest, highest, a row
                   per period, and how often it rose and for how long.
* around.py:       a moment -> everything watched that changed around it.
* how_often.py:    one entity -> what House Watch has learned about it.
* summarise.py:    the arithmetic behind those, with no Home Assistant imports.

Only entities House Watch watches (not ignored) and meters picked in
Configure can be looked up. People's locations can't.
"""
