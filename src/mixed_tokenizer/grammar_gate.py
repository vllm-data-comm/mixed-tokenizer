"""Conservative semantic admission for the fixed XGrammar v0.2.8 demo.

This is a trusted, pre-translation check of the native optimized Grammar, not
an alternative compiler or a promise to find every upstream defect. It rejects
the known Unicode character-class/lookahead defect family (F13) structurally.
Literal Unicode and ordinary whitespace remain allowed. Diagnostic compilation
deliberately does not call this module.
"""

from __future__ import annotations


def _reject_unicode_lookahead(grammar: dict) -> None:
    """Inspect actual expression/rule references, independent of rule names."""
    rules = grammar["rules"]
    data, offsets = grammar["grammar_expr_data"], grammar["grammar_expr_indptr"]
    pending = [rule[2] for rule in rules if rule[2] != -1]
    visited = set()
    while pending:
        expression = pending.pop()
        if expression in visited:
            continue
        visited.add(expression)
        position = offsets[expression]
        kind, size = data[position : position + 2]
        fields = data[position + 2 : position + 2 + size]
        if kind in (1, 2):  # CharacterClass / CharacterClassStar: flag, lo, hi, ...
            if any(value > 127 for value in fields[1:]):
                raise ValueError(
                    "semantic gate F13: Unicode character class in lookahead closure "
                    "requires separate native-backend certification"
                )
        elif kind in (5, 6):  # Sequence / Choices.
            pending.extend(fields)
        elif kind == 4 or (kind == 8 and fields[2] != 0):
            # Inspect the whole referenced body for RuleRef, or for Repeat
            # when at least one repetition is permitted.
            pending.append(rules[fields[0]][1])


def semantic_gate(original_optimized: dict) -> None:
    """Reject known native semantic conflicts before producing a normal artifact.

    Input must be the validated, *unsanitized* native optimized Grammar v16.
    Call this before byte relabeling and AST removal; a sanitized consumer IR
    lacks the Unicode lookahead evidence. This function does not mutate input.

    F13 conservatively rejects a non-ASCII character-class endpoint anywhere
    in a lookahead's transitive AST/rule closure. UTF-8 byte literals (including
    F12) do not trigger it. This is a bounded known-defect gate, not complete
    upstream semantic certification. Diagnostics must bypass this function
    explicitly within the trusted offline test process, never through a service
    request.
    """
    if (
        not isinstance(original_optimized, dict)
        or original_optimized.get("optimized") is not True
    ):
        raise ValueError("semantic gate requires a native optimized Grammar")
    if original_optimized.get("__VERSION__") != "v16":
        raise ValueError("semantic gate requires the fixed v16 serializer")
    _reject_unicode_lookahead(original_optimized)


def semantic_risks(original_optimized: dict) -> list[str]:
    """Record conservative families during an actual-compilation experiment."""
    try:
        _reject_unicode_lookahead(original_optimized)
    except ValueError as error:
        if not str(error).startswith("semantic gate F13:"):
            raise
        return [str(error)]
    return []
