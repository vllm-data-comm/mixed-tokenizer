"""Trusted compilation and digest helpers for model-level lazy canonicalizers."""

from __future__ import annotations

import hashlib

try:
    from llguidance import LLMixedCanonicalizer
except ImportError:
    LLMixedCanonicalizer = None


def compile_canonicalizer(
    mixed_artifact: bytes,
    native_tokenizer_json: bytes,
    permutation: bytes,
) -> bytes:
    if LLMixedCanonicalizer is None:
        raise RuntimeError(
            "lazy canonicalization requires the updated llguidance extension"
        )
    canonicalizer = LLMixedCanonicalizer.trusted_native(
        mixed_artifact, native_tokenizer_json, permutation
    )
    return canonicalizer.to_json()


def canonicalizer_sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()
