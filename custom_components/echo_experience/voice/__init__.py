"""One path for every spoken request, whichever room and device heard it.

agent.py   the conversation agent a pipeline selects
rules.py   what is decided without the model, in one order for every room
llm.py     the model, for the rest
answers.py what a finished command says, from its result
reply.py   who speaks: the device that listened, or the room's display
turn.py    who owns a request and what became of each thing it changed
trace.py   one line per request, without its words

The older path (the relay agent and the conversation fork) is untouched beside it. Which one a device uses is its
pipeline setting. See docs/unified-voice-architecture.md.
"""
