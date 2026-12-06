"""A scripted stand-in for the Anthropic client, so tests need no API key."""
from types import SimpleNamespace


def text(t):
    return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=t)])


def tool(name, input, id="t"):
    return SimpleNamespace(stop_reason="tool_use",
                           content=[SimpleNamespace(type="tool_use", id=id, name=name, input=input)])


class FakeClient:
    """Returns responses in order. An item may be a callable taking the request kwargs."""

    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        r = next(self.responses)
        return r(kw) if callable(r) else r


def _msg(stop, *blocks):
    return SimpleNamespace(stop_reason=stop, content=list(blocks))
