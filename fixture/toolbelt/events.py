"""In-process event bus."""
import itertools


class Bus:
    """Handlers with a higher priority run first, equal ones in the order they were added.

    A topic ending in '.*' receives everything below it: 'order.*' gets 'order.paid' and 'order.item.added'.
    """

    def __init__(self):
        self._handlers = []  # (-priority, counter, topic, handler), kept sorted
        self._counter = itertools.count()

    def on(self, topic, handler, priority=0):
        """Add a handler. Returns a function that removes it again and may be called more than once."""
        entry = (-priority, next(self._counter), topic, handler)
        self._handlers.append(entry)
        self._handlers.sort(key=lambda e: e[:2])

        def off():
            if entry in self._handlers:
                self._handlers.remove(entry)
        return off

    def once(self, topic, handler, priority=0):
        """Like `on`, but the handler runs a single time, also if it or another handler emits the same event again."""
        waiting = [handler]

        def run(event, payload):
            off()
            if waiting:
                waiting.pop()(event, payload)
        off = self.on(topic, run, priority)
        return off

    @staticmethod
    def _fits(topic, event):
        return topic == event or (topic.endswith(".*") and event.startswith(topic[:-1]))

    def emit(self, event, payload=None):
        """Call every handler that was registered when the event started, even if handlers add or remove others.

        One failing handler does not stop the rest: the errors are raised together at the end.
        """
        errors = []
        for _, _, topic, handler in list(self._handlers):
            if self._fits(topic, event):
                try:
                    handler(event, payload)
                except Exception as e:
                    errors.append(e)
        if errors:
            raise ExceptionGroup(f"handlers of '{event}' failed", errors)
