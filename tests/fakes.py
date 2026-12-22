"""디스코드 채널과 메시지 대역."""
from types import SimpleNamespace

import discord


def http_error(cls, status, code):
    return cls(SimpleNamespace(status=status, reason="x"), {"code": code, "message": "x"})


def not_found(code=10008):
    return http_error(discord.NotFound, 404, code)


def server_error():
    return http_error(discord.DiscordServerError, 503, 0)


class FakeChannel:
    """메시지를 {id: view}로 갖고, fail에 넣은 동작은 그 예외를 한 번씩 낸다."""

    def __init__(self):
        self.messages = {}
        self.fail = {"send": [], "edit": [], "delete": []}
        self.sent = []
        self.before_edit = None
        self._next = 100

    def _raise(self, action):
        if self.fail[action]:
            raise self.fail[action].pop(0)

    async def send(self, **kwargs):
        self._raise("send")
        self._next += 1
        self.messages[self._next] = kwargs["view"]
        self.sent.append(kwargs)
        return SimpleNamespace(id=self._next)

    def get_partial_message(self, message_id):
        async def edit(*, view, **kwargs):
            if self.before_edit:
                await self.before_edit()
            self._raise("edit")
            if message_id not in self.messages:
                raise not_found()
            self.messages[message_id] = view

        async def delete():
            self._raise("delete")
            if self.messages.pop(message_id, None) is None:
                raise not_found()

        return SimpleNamespace(
            id=message_id, edit=edit, delete=delete, to_reference=lambda **kwargs: message_id
        )
