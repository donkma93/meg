# -*- coding: utf-8 -*-
"""
MEGAMU DASHBOARD - MODULAR UI PACKAGE
Lazy-loads legacy CustomTkinter/Tkinter views so Qt6 native builds
importing `ui.state` or `ui.engine_sync` do not require `customtkinter`.
"""

from ui.theme import Colors, Fonts
from ui.state import AppStateManager

_LAZY_EXPORTS = {
    "UiIconFactory": ("ui.components.icons", "UiIconFactory"),
    "ModernDropdown": ("ui.components.dropdown", "ModernDropdown"),
    "CompactSlotCard": ("ui.components.cards", "CompactSlotCard"),
    "TrainSlotsView": ("ui.views.train_view", "TrainSlotsView"),
    "ProfilesConfigView": ("ui.views.profiles_view", "ProfilesConfigView"),
    "AutoLoginView": ("ui.views.autologin_view", "AutoLoginView"),
    "EventsView": ("ui.views.event_view", "EventsView"),
    "LogsAndToolsView": ("ui.views.logs_view", "LogsAndToolsView"),
}


def __getattr__(name):
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module 'ui' has no attribute {name!r}")
    mod_name, attr_name = target
    import importlib
    mod = importlib.import_module(mod_name)
    return getattr(mod, attr_name)
