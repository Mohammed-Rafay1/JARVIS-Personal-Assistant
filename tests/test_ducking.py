"""Other apps' volume (18 Nov: Chrome ended at 0%, Spotify 2%): lowered during a call, always put back, never
compounding, and recovered after Jarvis was stopped mid-call."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from jarvis.audio.ducking import Ducker  # noqa: E402


class Vol:
    def __init__(self, v):
        self.v = v

    def GetMasterVolume(self):
        return self.v

    def SetMasterVolume(self, v, _ctx):
        self.v = v


class Sess:
    def __init__(self, name, pid, v, state=1):
        self.ProcessId = pid
        self.State = state
        self.Process = type("P", (), {"name": lambda s, n=name: n})()
        self.SimpleAudioVolume = Vol(v)


class Mixer:
    """Windows' per-app volumes; it remembers them by app, as Windows does."""
    def __init__(self, **apps):
        self.apps = {n: v for n, v in apps.items()}
        self.silent = set()   # apps not playing right now: no audio session, but Windows keeps their volume
        self.idle = set()     # apps with an audio session that isn't making sound right now
        self.pid = 100

    def sessions(self):
        self.pid += 1
        out = [Sess(n, self.pid, v, 0 if n in self.idle else 1) for n, v in self.apps.items() if n not in self.silent]
        self._live = out
        return out

    def sync(self):
        for s in self._live:
            self.apps[s.Process.name()] = s.SimpleAudioVolume.v


def _ducker(mixer, path, level=0.25):
    d = Ducker.__new__(Ducker)
    d.level, d.enabled, d.state_path, d._saved, d._set, d._active, d._told = level, True, path, {}, {}, False, ""
    from concurrent.futures import ThreadPoolExecutor
    d.pool = ThreadPoolExecutor(1)
    import threading
    d._lock = threading.Lock()
    d._sessions = lambda: iter(mixer.sessions())
    return d


def test_lowered_during_a_call_and_put_back(tmp_path):
    m = Mixer(**{"chrome.exe": 1.0, "spotify.exe": 0.8})
    d = _ducker(m, tmp_path / "d.json")
    d.duck()
    m.sync()
    assert m.apps == {"chrome.exe": 0.25, "spotify.exe": 0.2} and (tmp_path / "d.json").is_file()
    d.restore()
    m.sync()
    assert m.apps == {"chrome.exe": 1.0, "spotify.exe": 0.8} and not (tmp_path / "d.json").exists()


def test_stopped_mid_call_is_recovered_on_the_next_start_and_never_compounds(tmp_path):
    m = Mixer(**{"chrome.exe": 1.0})
    path = tmp_path / "d.json"
    d = _ducker(m, path)
    d.duck()
    m.sync()                       # Jarvis is force-stopped here: no restore
    assert m.apps["chrome.exe"] == 0.25
    d2 = _ducker(m, path)          # the next start
    d2.recover()
    m.sync()
    assert m.apps["chrome.exe"] == 1.0 and not path.exists()
    for _ in range(5):             # many calls later, still a quarter of the real volume
        d2.duck()
        m.sync()
        assert m.apps["chrome.exe"] == 0.25
        d2.restore()
        m.sync()
    assert m.apps["chrome.exe"] == 1.0


def test_app_restarted_mid_call_still_gets_its_volume_back(tmp_path):
    m = Mixer(**{"chrome.exe": 0.9})
    d = _ducker(m, tmp_path / "d.json")
    d.duck()
    m.sync()
    d.restore()                    # new session objects and process ids: matched by app name
    m.sync()
    assert m.apps["chrome.exe"] == 0.9


def test_an_app_that_went_quiet_mid_call_gets_its_volume_back_later_and_never_compounds(tmp_path):
    """28 Nov: Chrome at 0% and Remote Desktop at 2% again. An app that stopped playing during the call wasn't
    there to be put back, Jarvis forgot it, Windows kept the lowered volume, and the next call lowered that."""
    m = Mixer(**{"chrome.exe": 1.0, "msrdc.exe": 1.0})
    path = tmp_path / "d.json"
    d = _ducker(m, path)
    for _ in range(4):
        d.duck()
        m.sync()
        assert m.apps["chrome.exe"] == 0.25          # a quarter of the real volume, every time
        m.silent = {"chrome.exe"}                    # the video ends mid-call
        d.restore()
        m.sync()
        assert m.apps["msrdc.exe"] == 1.0 and path.is_file()   # Chrome's volume is still on file
        m.silent = set()                             # Chrome plays again, at the volume Windows kept
    d.restore()                                      # the next time Jarvis goes idle
    m.sync()
    assert m.apps == {"chrome.exe": 1.0, "msrdc.exe": 1.0} and not path.exists()


def test_a_volume_you_changed_during_the_call_is_left_alone(tmp_path):
    m = Mixer(**{"spotify.exe": 0.8})
    d = _ducker(m, tmp_path / "d.json")
    d.duck()
    m.sync()
    m.apps["spotify.exe"] = 0.5                      # you turned Spotify up yourself while Jarvis listened
    d.restore()
    m.sync()
    assert m.apps["spotify.exe"] == 0.5


def test_a_file_from_the_old_version_is_still_put_back(tmp_path):
    import json
    m = Mixer(**{"chrome.exe": 0.25})
    path = tmp_path / "d.json"
    path.write_text(json.dumps({"chrome.exe": 1.0}), encoding="utf-8")
    d = _ducker(m, path)
    d.recover()
    m.sync()
    assert m.apps["chrome.exe"] == 1.0 and not path.exists()


def test_lower_and_put_back_happen_in_order_and_quit_puts_everything_back(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    m = Mixer(**{"chrome.exe": 1.0})
    d = _ducker(m, tmp_path / "d.json")
    d.pool = ThreadPoolExecutor(1)
    d.duck_later()          # you wake Jarvis...
    d.restore_later()       # ...and close it at once: put back after the lowering, never before
    d.duck_later()          # woken again just before quitting
    d.close()               # quit: the queued lowering finishes, then everything is put back
    m.sync()
    assert m.apps["chrome.exe"] == 1.0 and not (tmp_path / "d.json").exists()
    d.duck_later()          # anything after quitting is ignored
    d.restore_later()


def test_apps_not_making_sound_are_left_alone(tmp_path):
    """1 Dec: Remote Desktop and Windows' shell were lowered while silent, then closed their audio before they
    could be put back."""
    m = Mixer(**{"spotify.exe": 1.0, "msrdc.exe": 1.0, "shellexperiencehost.exe": 1.0})
    m.idle = {"msrdc.exe", "shellexperiencehost.exe"}
    d = _ducker(m, tmp_path / "d.json")
    d.duck()
    m.sync()
    assert m.apps == {"spotify.exe": 0.25, "msrdc.exe": 1.0, "shellexperiencehost.exe": 1.0}


def test_a_quiet_app_is_put_back_soon_after_it_plays_again(tmp_path):
    m = Mixer(**{"chrome.exe": 1.0})
    path = tmp_path / "d.json"
    d = _ducker(m, path)
    d.duck()
    m.sync()
    m.silent = {"chrome.exe"}
    d.restore()                 # Jarvis goes idle; Chrome isn't playing
    d._tick(); d.pool.shutdown(wait=True)
    assert m.apps["chrome.exe"] == 0.25 and path.is_file()
    m.silent = set()            # Chrome plays again: the watcher puts it back, no call needed
    d.pool = __import__("concurrent.futures").futures.ThreadPoolExecutor(1)
    d._tick(); d.pool.shutdown(wait=True)
    m.sync()
    assert m.apps["chrome.exe"] == 1.0 and not path.exists()
