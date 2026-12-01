"""Lower other apps' volume while you talk to Jarvis, then put it back.

18 Nov: Chrome had ended up at 0% and Spotify at 2%. Each call lowered apps to a quarter of their *current*
volume, and when Jarvis was stopped mid-call (a crash, a forced restart) they were never put back, so the next
call took a quarter of the lowered level (100 -> 25 -> 6 -> 1.5 -> 0), and Windows remembers each app's volume.
Now the volumes from before are written to disk first and put back on the next start if Jarvis didn't get to
do it; apps are matched by name (an app that restarts mid-call still gets its volume back).

28 Nov: Chrome at 0% and Remote Desktop at 2% again. An app that stopped playing during the call (a video ended)
has no audio session when Jarvis puts volumes back, so it was skipped and forgotten, while Windows kept its
lowered volume for the next time it played; the next call then lowered that. Now an app that isn't there stays
on file until it plays again and Jarvis next goes idle, and lowering always starts from the volume on file. A
volume you changed yourself while it was lowered is left as you set it.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

log = logging.getLogger(__name__)


def _state_file() -> Path:
    from ..config import DATA

    return DATA / "ducked.json"


class Ducker:
    def __init__(self, level: float = 0.25, enabled: bool = True, state_path: Path | None = None) -> None:
        self.level = level
        self.enabled = enabled
        self.state_path = Path(state_path) if state_path else _state_file()
        self._saved: dict[str, float] = {}    # app (exe name) -> its volume before Jarvis lowered it
        self._set: dict[str, float] = {}      # app -> the volume Jarvis lowered it to (to spot your own changes)
        self._active = False                  # lowered right now (a call is on)
        self._lock = threading.Lock()
        # one thread, so "lower" and "put back" always happen in the order they were asked for
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="ducking")
        self._told = ""                       # the apps last reported as waiting to be put back
        self.recover()
        threading.Thread(target=self._watch, name="ducking-watch", daemon=True).start()

    def _watch(self) -> None:
        import time

        while True:
            time.sleep(10)
            self._tick()

    def _tick(self) -> None:
        """An app still on file (it went quiet mid-call) gets its volume back within seconds of playing again,
        not only the next time Jarvis goes idle (1 Dec: Jarvis quit first, and they stayed at 25%)."""
        if self._saved and not self._active:
            self.restore_later()

    def _sessions(self):
        import comtypes
        from pycaw.pycaw import AudioUtilities

        try:
            comtypes.CoInitialize()
        except OSError:
            pass
        me = os.getpid()
        for s in AudioUtilities.GetAllSessions():
            if s.Process is None or s.ProcessId == me:
                continue
            yield s

    @staticmethod
    def _name(s) -> str:
        try:
            return s.Process.name().lower()
        except Exception:
            return f"pid{s.ProcessId}"

    def _write(self) -> None:
        try:
            if not self._saved:
                self.state_path.unlink(missing_ok=True)
                return
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            data = {n: {"was": v, "set": self._set.get(n)} for n, v in self._saved.items()}
            self.state_path.write_text(json.dumps(data), encoding="utf-8")
        except OSError as e:
            log.warning("couldn't save app volumes: %s", e)

    def duck_later(self) -> None:
        try:
            self.pool.submit(self.duck)
        except RuntimeError:   # Jarvis is closing: nothing is lowered any more
            pass

    def restore_later(self) -> None:
        try:
            self.pool.submit(self.restore)
        except RuntimeError:   # closing: close() has already put everything back
            pass

    def close(self) -> None:
        """On quit or restart: finish anything queued (a late "lower" mustn't land after this), then put back."""
        self.pool.shutdown(wait=True)
        self.restore()

    def duck(self) -> None:
        if not self.enabled:
            return
        with self._lock:
            if self._active:
                return
            try:
                # only apps making sound right now (1 Dec: quiet ones like Remote Desktop and Windows' shell were
                # lowered too, then closed their audio before they could be put back). State 1 = active.
                sessions = [s for s in self._sessions() if getattr(s, "State", 1) == 1]
                seen: dict[str, float] = {}
                for s in sessions:   # an app can have several sessions (Chrome): keep its loudest
                    n = self._name(s)
                    seen[n] = max(seen.get(n, 0.0), float(s.SimpleAudioVolume.GetMasterVolume()))
                for n, v in seen.items():
                    # still on file from an earlier call (it went quiet before it could be put back): that's its
                    # real volume, not the lowered one it plays at now
                    self._saved.setdefault(n, v)
                    self._set[n] = round(self._saved[n] * self.level, 4)
                self._write()        # on disk before anything is lowered
                for s in sessions:
                    vol = s.SimpleAudioVolume
                    vol.SetMasterVolume(min(float(vol.GetMasterVolume()), self._set[self._name(s)]), None)
                self._active = True
            except Exception as e:
                log.warning("couldn't lower other apps' volume: %s", e)

    def restore(self) -> None:
        with self._lock:
            self._active = False
            if not self._saved:
                return
            back, mine = [], []
            try:
                for s in self._sessions():
                    n = self._name(s)
                    if n not in self._saved:
                        continue
                    vol = s.SimpleAudioVolume
                    try:
                        cur, low = float(vol.GetMasterVolume()), self._set.get(n)
                        if low is None or cur <= low + 0.02:
                            vol.SetMasterVolume(self._saved[n], None)
                            back.append(n)
                        else:
                            mine.append(n)   # you changed it during the call: yours stands
                    except Exception as e:
                        log.warning("couldn't put back %s's volume: %s", n, e)
            except Exception as e:
                log.warning("couldn't put back app volumes: %s", e)
            for n in set(back) | set(mine):
                self._saved.pop(n, None)
                self._set.pop(n, None)
            waiting = ", ".join(f"{n} {round(v * 100)}%" for n, v in sorted(self._saved.items()))
            if waiting and waiting != self._told:   # not playing right now: put back when it plays again
                log.info("app volume to put back when it plays again: %s", waiting)
            if back:
                log.info("app volume put back: %s", ", ".join(sorted(set(back))))
            self._told = waiting
            self._write()

    def recover(self) -> None:
        """Volumes Jarvis lowered but never put back (it was stopped mid-call, or the app had gone quiet): put
        them back now, or once the app plays again."""
        try:
            saved = json.loads(self.state_path.read_text(encoding="utf-8")) if self.state_path.is_file() else {}
        except (OSError, ValueError):
            saved = {}
        if not saved:
            return
        for n, v in saved.items():
            if isinstance(v, dict):
                self._saved[str(n)] = float(v.get("was", 1.0))
                if v.get("set") is not None:
                    self._set[str(n)] = float(v["set"])
            else:   # the file from before 28 Nov: just the old volume
                self._saved[str(n)] = float(v)
        log.info("putting back app volumes left lowered: %s",
                 ", ".join(f"{k} {round(v * 100)}%" for k, v in self._saved.items()))
        self.restore()
