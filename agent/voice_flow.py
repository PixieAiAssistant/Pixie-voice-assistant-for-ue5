"""voice_flow.py — speech-flow helpers that keep Pixie from talking over the user mid-phrase.

Two pieces do the job:

* the server's automatic activity detection (VAD) is tuned from config.json: a longer end-of-turn silence
  (`vad_silence_ms`, 1.15 s by default) and a less eager end-of-speech detector (`vad_end_sensitivity: low`),
  so a short pause in the middle of a sentence no longer ends the user's turn;
* a local hold — while the microphone still hears the user's voice (RMS above the noise floor), the first
  audio chunk of a reply waits until the voice has been quiet for `voice_hold_ms` (bounded by
  HOLD_MAX_SECONDS), even if the server decided to answer early.

Pure standard library, no audio or Gemini dependency: fully unit-testable.
"""

from __future__ import annotations

DEFAULT_SILENCE_MS = 1150          # how long a pause ends the user's turn (server VAD)
DEFAULT_PREFIX_MS = 300            # speech needed before the server commits a turn
DEFAULT_HOLD_MS = 450              # local hold after the last voice frame heard on the microphone
DEFAULT_END_SENSITIVITY = "low"    # low = the server ends the user's speech less often
DEFAULT_START_SENSITIVITY = "high"
DEFAULT_VOICE_MIN_RMS = 300.0      # 16-bit PCM RMS that always counts as voice (above room noise)
DEFAULT_NOISE_FLOOR = 120.0
HOLD_MAX_SECONDS = 4.0             # never hold a reply longer than this, whatever the microphone hears


def _int_between(value, default: int, low: int, high: int) -> int:
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def vad_settings(config: dict | None) -> tuple[int, int, str, str]:
    """(silence_ms, prefix_ms, end_sensitivity, start_sensitivity) from config.json with sane clamps."""
    cfg = config or {}
    silence = _int_between(cfg.get("vad_silence_ms"), DEFAULT_SILENCE_MS, 300, 4000)
    prefix = _int_between(cfg.get("vad_prefix_ms"), DEFAULT_PREFIX_MS, 0, 2000)
    end = str(cfg.get("vad_end_sensitivity") or DEFAULT_END_SENSITIVITY).strip().lower()
    if end not in ("low", "high"):
        end = DEFAULT_END_SENSITIVITY
    start = str(cfg.get("vad_start_sensitivity") or DEFAULT_START_SENSITIVITY).strip().lower()
    if start not in ("low", "high"):
        start = DEFAULT_START_SENSITIVITY
    return silence, prefix, end, start


def activity_detection_kwargs(settings: tuple[int, int, str, str]) -> dict:
    """Settings → keyword arguments for types.AutomaticActivityDetection (Gemini enum member names)."""
    silence, prefix, end, start = settings
    return {
        "disabled": False,
        "silence_duration_ms": silence,
        "prefix_padding_ms": prefix,
        "end_of_speech_sensitivity": "END_SENSITIVITY_" + str(end).upper(),
        "start_of_speech_sensitivity": "START_SENSITIVITY_" + str(start).upper(),
    }


def hold_seconds(config: dict | None) -> float:
    """How long the microphone must stay quiet before a reply may start (0 = no local hold)."""
    ms = _int_between((config or {}).get("voice_hold_ms"), DEFAULT_HOLD_MS, 0, 3000)
    return ms / 1000.0


class VoiceActivity:
    """Local voice detector on microphone RMS.

    A loud-enough frame counts as voice and moves `last_voice` to `now`. Quiet frames slowly follow the
    room noise floor (`threshold` rises with it), so a quiet constant background does not count as speech.
    A loud constant sound still counts as voice; the playback hold is bounded by HOLD_MAX_SECONDS.
    """

    def __init__(self, min_rms: float = DEFAULT_VOICE_MIN_RMS, floor: float = DEFAULT_NOISE_FLOOR) -> None:
        self.min_rms = float(min_rms)
        self.floor = float(floor)
        self.last_voice = 0.0

    def threshold(self) -> float:
        return max(self.min_rms, self.floor * 2.5)

    def update(self, rms, now: float) -> bool:
        """Feed one microphone frame; True when it is voice (and `last_voice` becomes `now`)."""
        rms = float(rms or 0.0)
        if rms > self.threshold():
            self.last_voice = float(now)
            return True
        self.floor = 0.95 * self.floor + 0.05 * rms
        return False

    def quiet_for(self, now: float) -> float:
        """Seconds since the last voice frame (infinite before the first one)."""
        if not self.last_voice:
            return float("inf")
        return max(0.0, float(now) - self.last_voice)


def hold_wait(now: float, user_voice_until: float, hold: float, started_wait: float,
              max_hold: float = HOLD_MAX_SECONDS) -> float:
    """Seconds the playback of a reply must still wait before it may start.

    0 = ready to speak: either there is no local hold, the microphone has been quiet for `hold` seconds
    (`now >= user_voice_until`), or the wait already reached `max_hold`.
    """
    if hold <= 0:
        return 0.0
    if now - started_wait >= max_hold:
        return 0.0
    return max(0.0, float(user_voice_until) - float(now))
