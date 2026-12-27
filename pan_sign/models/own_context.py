"""What one of our methods tells the next through the context.

Anybody who calls a method over RPC sends a context along. That is JSON, so it can never
hold one of these: what ends up in the log is only ever said by our own code.
"""


class Own:
    def __init__(self, value):
        self.value = value


def own(env, key):
    value = env.context.get(key)
    return value.value if isinstance(value, Own) else None
