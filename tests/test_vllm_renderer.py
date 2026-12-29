from __future__ import annotations

import importlib
import sys
from types import ModuleType

import pytest


def _load_renderer(monkeypatch: pytest.MonkeyPatch, *, current_vllm: bool):
    class ChatTemplateResolutionError(ValueError):
        pass

    class BaseRenderer:
        pass

    vllm = ModuleType("vllm")
    vllm.__path__ = []
    renderers = ModuleType("vllm.renderers")
    renderers.__path__ = []
    base = ModuleType("vllm.renderers.base")
    base.BaseRenderer = BaseRenderer
    modules = {
        "vllm": vllm,
        "vllm.renderers": renderers,
        "vllm.renderers.base": base,
    }
    if current_vllm:
        chat_utils = ModuleType("vllm.renderers.chat_utils")
        chat_utils.ChatTemplateResolutionError = ChatTemplateResolutionError
        modules["vllm.renderers.chat_utils"] = chat_utils
        modules["vllm.exceptions"] = None
    else:
        exceptions = ModuleType("vllm.exceptions")
        exceptions.ChatTemplateResolutionError = ChatTemplateResolutionError
        modules["vllm.exceptions"] = exceptions
        modules["vllm.renderers.chat_utils"] = None
    monkeypatch.setattr(sys, "modules", sys.modules.copy())
    sys.modules.update(modules)
    sys.modules.pop("mixed_tokenizer.vllm_renderer", None)
    module = importlib.import_module("mixed_tokenizer.vllm_renderer")
    assert module.ChatTemplateResolutionError is ChatTemplateResolutionError
    return module


def test_renderer_imports_chat_error_from_current_vllm(monkeypatch):
    _load_renderer(monkeypatch, current_vllm=True)


def test_renderer_imports_chat_error_from_legacy_vllm(monkeypatch):
    _load_renderer(monkeypatch, current_vllm=False)
