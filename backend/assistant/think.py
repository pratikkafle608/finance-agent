"""Strips DeepSeek-R1 `<think>...</think>` reasoning blocks from a token stream.

DeepSeek-R1 emits its chain-of-thought wrapped in <think> tags before the
actual answer. The tags can land split across separate stream chunks, so
this holds back a short tail of text until a partial tag is resolved.
"""

THINK_OPEN = "<think>"
THINK_CLOSE = "</think>"


class ThinkTagFilter:
    def __init__(self):
        self._buffer = ""
        self._inside_think = False

    def feed(self, chunk: str) -> str:
        self._buffer += chunk
        output = []

        while self._buffer:
            marker = THINK_CLOSE if self._inside_think else THINK_OPEN
            idx = self._buffer.find(marker)

            if idx == -1:
                # No full marker in the buffer yet: hold back just enough
                # trailing characters to catch a marker split across the
                # next feed() call, and release the rest now.
                hold_back = len(marker) - 1
                safe_len = max(0, len(self._buffer) - hold_back)
                if not self._inside_think:
                    output.append(self._buffer[:safe_len])
                self._buffer = self._buffer[safe_len:]
                break

            if not self._inside_think:
                output.append(self._buffer[:idx])
            self._buffer = self._buffer[idx + len(marker):]
            self._inside_think = not self._inside_think

        return "".join(output)

    def flush(self) -> str:
        """Call once the source stream ends to release any trailing text."""
        remainder = "" if self._inside_think else self._buffer
        self._buffer = ""
        return remainder
