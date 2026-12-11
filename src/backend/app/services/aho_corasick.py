"""Pure-Python, zero-dependency Aho-Corasick multi-pattern automaton.

Provides O(L + z) single-pass overlapping substring matching with BFS failure
links, pre-merged immutable suffix outputs, and an O(1) ASCII word-boundary
guard tailored for English e-commerce queries, model codes, and CIR modifiers.
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from typing import Generic, Iterator, TypeVar

T = TypeVar("T")

VALID_MATCH_MODES: frozenset[str] = frozenset({"auto", "substring", "ascii_word"})


@dataclass(frozen=True, slots=True)
class Match(Generic[T]):
    """Immutable single match emitted by AhoCorasickAutomaton.iter_matches()."""

    start: int
    end: int
    pattern: str
    payload: T


class _Node(Generic[T]):
    """Compact slotted trie node with O(1) character transition table."""

    __slots__ = ("children", "fail", "outputs")

    def __init__(self) -> None:
        self.children: dict[str, _Node[T]] = {}
        self.fail: _Node[T] | None = None
        self.outputs: list[tuple[str, T]] | tuple[tuple[str, T], ...] = []


def is_ascii_word_bounded(text: str, start: int, end: int) -> bool:
    """O(1) boundary check ensuring match is not embedded inside an ASCII word.

    Returns True iff the character immediately before `start` (if any) and the
    character immediately after `end` (if any) are NOT ASCII alphanumeric.

    Examples:
        - "red" in "red sneakers"      -> True
        - "red" in "credit card"       -> False
        - "tan" in "titanium watch"    -> False
        - "lg" in "lg oled tv"         -> True
        - "lg" in "algorithm"          -> False
    """
    if start > 0:
        prev = text[start - 1]
        if prev.isascii() and prev.isalnum():
            return False
    if end < len(text):
        nxt = text[end]
        if nxt.isascii() and nxt.isalnum():
            return False
    return True


def matches_mode(
    text: str,
    start: int,
    end: int,
    pattern: str,
    match_mode: str,
) -> bool:
    """Check whether a matched span satisfies the configured match mode."""
    if match_mode == "substring":
        return True
    if match_mode == "ascii_word":
        return is_ascii_word_bounded(text, start, end)
    if match_mode == "auto":
        return is_ascii_word_bounded(text, start, end) if pattern.isascii() else True
    raise ValueError(f"Unsupported match_mode: {match_mode!r}")


class AhoCorasickAutomaton(Generic[T]):
    """Pure-Python Aho-Corasick automaton with pre-merged immutable outputs."""

    def __init__(self) -> None:
        self._root: _Node[T] = _Node()
        self._node_count: int = 1
        self._pattern_count: int = 0
        self._build_ms: float = 0.0
        self._is_built: bool = False

    @property
    def node_count(self) -> int:
        return self._node_count

    @property
    def pattern_count(self) -> int:
        return self._pattern_count

    @property
    def build_ms(self) -> float:
        return self._build_ms

    @property
    def is_built(self) -> bool:
        return self._is_built

    def add_word(self, pattern: str, payload: T) -> None:
        """Insert a non-empty pattern and payload into the trie before build()."""
        if self._is_built:
            raise RuntimeError("Cannot mutate AhoCorasickAutomaton after build() has been called.")
        if not pattern:
            raise ValueError("AhoCorasickAutomaton pattern must be a non-empty string.")

        node = self._root
        for ch in pattern:
            nxt = node.children.get(ch)
            if nxt is None:
                nxt = _Node()
                node.children[ch] = nxt
                self._node_count += 1
            node = nxt

        assert isinstance(node.outputs, list)
        node.outputs.append((pattern, payload))
        self._pattern_count += 1

    def build(self) -> None:
        """Compute BFS failure links and merge suffix outputs into immutable tuples."""
        if self._is_built:
            return

        t0 = time.perf_counter()
        root = self._root
        root.fail = root
        root.outputs = ()

        queue: deque[_Node[T]] = deque()
        for child in root.children.values():
            child.fail = root
            child.outputs = tuple(child.outputs)
            queue.append(child)

        while queue:
            current = queue.popleft()
            for ch, child in current.children.items():
                queue.append(child)

                fail_node = current.fail
                assert fail_node is not None
                while fail_node is not root and ch not in fail_node.children:
                    fail_node = fail_node.fail
                    assert fail_node is not None

                target_fail = fail_node.children.get(ch, root)
                child.fail = target_fail
                if target_fail.outputs:
                    child.outputs = tuple(child.outputs) + tuple(target_fail.outputs)
                else:
                    child.outputs = tuple(child.outputs)

        self._build_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        self._is_built = True

    def iter_matches(self, text: str) -> Iterator[Match[T]]:
        """Yield all overlapping matches in `text` in a single O(L + z) pass."""
        if not self._is_built:
            raise RuntimeError("AhoCorasickAutomaton.build() must be called before iter_matches().")
        if not text:
            return

        root = self._root
        node = root
        for idx, ch in enumerate(text):
            while node is not root and ch not in node.children:
                node = node.fail  # type: ignore[assignment]
            nxt = node.children.get(ch)
            if nxt is not None:
                node = nxt
            if node.outputs:
                end = idx + 1
                for pattern, payload in node.outputs:
                    yield Match(
                        start=end - len(pattern),
                        end=end,
                        pattern=pattern,
                        payload=payload,
                    )
