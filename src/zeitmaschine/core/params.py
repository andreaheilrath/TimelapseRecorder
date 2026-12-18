"""Tunable parameters from spec section 10 (docs/interaction.md)."""

import dataclasses
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Self


@dataclass(frozen=True)
class Params:  # pylint: disable=too-many-instance-attributes
    """Start values of spec section 10, one field per spec parameter.

    Times are in seconds. tempo is how fast normal playback is: at 1x the
    display shows grund_fps pictures a second, every tempo-th frame of the
    scene; a scene may have its own. Ride speeds are multiples of 1x.
    """

    grund_fps: int = 30
    tempo: int = 3
    spul_start: float = 2.0
    # SPUL_MAX depends on the scene length, see spul_max().
    spul_max_szene_s: float = 8.0
    rampe: float = 1.5
    min_fahrt: float = 0.4
    ausrollen: float = 0.15
    ende_halten: float = 2.0
    ruecklauf: float = 3.0
    anfahren: float = 0.5
    vorschau_dauer: float = 3.0
    overlay_nachlauf: float = 2.0
    inaktiv_timeout: float = 60.0
    klemm_timeout: float = 20.0
    service_halten: float = 5.0
    # LIVE_FRISCH in multiples of the recording interval.
    live_frisch_intervalle: float = 3.0

    def play_fps(self, tempo: int | None = None) -> int:
        """Frames of the scene per second at 1x, at tempo or the default."""
        return self.grund_fps * (tempo or self.tempo)

    def spul_max(self, frame_count: int, tempo: int | None = None) -> float:
        """Speed that plays the whole scene in spul_max_szene_s.

        Never below spul_start, so holding never slows down short scenes.
        """
        whole_scene = frame_count / (
            self.play_fps(tempo) * self.spul_max_szene_s
        )
        return max(self.spul_start, whole_scene)

    @classmethod
    def from_mapping(cls, mapping: Mapping[str, Any]) -> Self:
        """Return the defaults with the overrides in mapping applied.

        Raises ValueError naming the key for an unknown key or a value that
        is not a finite positive number of the field's type.
        """
        defaults = cls()
        names = {field.name for field in dataclasses.fields(cls)}
        overrides = {}
        for key, value in mapping.items():
            if key not in names:
                raise ValueError(f"unknown parameter: {key}")
            kind = type(getattr(defaults, key))
            # A float field also takes an int, as config files write "2".
            allowed = int if kind is int else (int, float)
            # bool is a subclass of int but never a valid number here.
            if isinstance(value, bool) or not isinstance(value, allowed):
                raise ValueError(
                    f"{key}: expected {kind.__name__}, got {value!r}"
                )
            if not math.isfinite(value) or value <= 0:
                raise ValueError(
                    f"{key}: must be finite and positive, got {value!r}"
                )
            overrides[key] = kind(value)
        return dataclasses.replace(defaults, **overrides)
