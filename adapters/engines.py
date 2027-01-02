"""The programs and models that a free tool runs on this computer and that the package does not hold. They are fetched once,
when the tool is first used, checked by their checksum and kept, as the media tools are (`audio.ensure_local_media_tools`).
After that they work without a network. `kit/models/engines.yaml` lists them.

A wheel is only unpacked, into a folder of OpenClips. Nothing is installed, no `pip` is needed, and the person's own Python
stays as it was. A transfer that breaks off goes on where it stopped."""
from __future__ import annotations

import functools
import hashlib
import importlib
import os
import platform
import re
import shutil
import sys
import sysconfig
import time
import urllib.request
import zipfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

import yaml

from adapters import audio, env, given, paths

CHUNK = 1 << 18
TRIES = 4
SPARE = 300_000_000        # bytes that stay free on the disk beside what is fetched
near: Path | None = None   # the Workspace of the call. It holds what is fetched where the shared folder cannot be written to


class Unfit(RuntimeError):
    """This computer cannot run it, now or later. The text says why, in words that follow "because"."""


class NotHere(given.Unusable):
    """It is not on this computer yet and could not be fetched now."""

    def __init__(self, why: str):
        super().__init__(f"the model for this is not on this computer yet, and it could not be fetched ({why})",
                         "Connect this computer to the internet once and make the same call again. What came already is kept. The paid way, --where service, needs no model here and shows its price first.")


@functools.lru_cache(maxsize=1)
def _list() -> dict:
    return yaml.safe_load((paths.models_dir() / "engines.yaml").read_text(encoding="utf-8"))


class NoRoom(given.Unusable):
    """What is fetched has no folder that this user may write to."""

    def __init__(self, folder: Path, why: str):
        super().__init__(f"the model for this is fetched once and kept, and {folder} cannot be written to ({why})",
                         "Put `--workspace <folder>` before the command, with a folder that you can write to. The model is then kept there. It costs nothing.")


def _home() -> Path:
    """One folder for this user, so that one copy serves every Workspace, or the Workspace of the call where that one is closed."""
    shared = env.default_data_dir() / "engines"
    return shared if near is None or _open_to_us(shared) else near / "engines"


def _open_to_us(folder: Path) -> bool:
    """Whether this user can write there, or make it."""
    there = next((one for one in (folder, *folder.parents) if os.path.exists(one)), folder)
    return os.access(there, os.W_OK | os.X_OK)


def _place(name: str, files: Iterable[str] = ("",)) -> Path:
    """Where one thing of a set lies: in the shared folder when all of it is there already, also when that can only be read, or
    when the rest can be put there."""
    shared = env.default_data_dir() / "engines" / name
    whole = all(os.path.exists(shared / one) for one in files)
    return shared if near is None or whole or _open_to_us(shared) else near / "engines" / name


def _memory() -> int:
    """The bytes of memory that this computer has, or 0 when nobody can say."""
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, ValueError, OSError):
        return 0


def _system() -> tuple[int, int] | None:
    """The version that a wheel is built for: of macOS, or of the C library of a Linux. None where neither counts."""
    if sys.platform == "darwin":
        told = platform.mac_ver()[0]
    elif sys.platform.startswith("linux"):
        kind, told = platform.libc_ver()
        if kind != "glibc":
            return 0, 0
    else:
        return None
    found = re.match(r"(\d+)\.?(\d*)", told or "")
    return (int(found[1]), int(found[2] or 0)) if found else (0, 0)


def _wheel(name: str) -> tuple[str, int, str]:
    """The file of a program for this Python and this computer: its address, its bytes and its checksum."""
    files, place = _list()["wheels"][name]["files"], audio.platform_static_key()
    if "any" in files:
        return tuple(files["any"])
    here = f"{sys.platform} {platform.machine()}"
    if sysconfig.get_config_var("Py_GIL_DISABLED"):
        raise Unfit("this Python runs without its global lock, and no build of the program does")
    python = f"cp{sys.version_info.major}{sys.version_info.minor}"
    found = files.get(f"{python}-{place}") or files.get(str(place))
    if not found:
        raise Unfit(f"there is no build of the program for Python {sys.version_info.major}.{sys.version_info.minor} on {here}")
    needs = re.search(r"macosx_(\d+)_(\d+)|manylinux_(\d+)_(\d+)[^.]*\.whl", found[0])
    has = _system()
    if needs and has is not None:
        least = tuple(int(n) for n in needs.groups() if n is not None)
        if has < least:
            raise Unfit(f"the program needs {'macOS' if sys.platform == 'darwin' else 'a Linux with glibc'} {'.'.join(map(str, least)).removesuffix('.0')} or newer")
    return tuple(found)


def _files(name: str) -> list[tuple[Path, tuple[str, int, str], bool]]:
    """Every file of a set: where it lies in the end, what is fetched, and whether it is a wheel to unpack."""
    wanted = _list()["sets"][name]
    out = []
    for one in wanted["wheels"]:
        file = _wheel(one)
        out.append((_place(f"{one}-{_list()['wheels'][one]['version']}-{file[2][:8]}"), file, True))
    out += [(_folder(name) / rel, tuple(file), False) for rel, file in _list()["models"][wanted["model"]]["files"].items()]
    return out


def _folder(name: str) -> Path:
    """Where the model of a set lies. Another edition of it gets another folder."""
    model = _list()["sets"][name]["model"]
    files = _list()["models"][model]["files"]
    marks = "".join(file[2] for file in files.values())
    return _place(f"{model}-{hashlib.sha256(marks.encode()).hexdigest()[:8]}", files)


def unfit(name: str) -> str:
    """Why this computer cannot run a set, or nothing when it can."""
    try:
        _files(name)
    except Unfit as no:
        return str(no)
    least, has = _list()["sets"][name].get("memory", 0), _memory()
    if has and has < least:
        return f"it needs a computer with 8 GB of memory, and this one has {has / 1e9:.0f} GB"
    return ""


def mark(name: str) -> str:
    """The mark of a set: another model, other programs or another way to use them may give another answer."""
    wanted = _list()["sets"][name]
    return " ".join([_folder(name).name, f"edition {wanted.get('edition', 1)}", *(f"{one} {_list()['wheels'][one]['version']}" for one in wanted["wheels"])])


def missing(name: str) -> int:
    """How many bytes are still to be fetched before a set can run."""
    return sum(max(0, file[1] - _got(_part(file))) for there, file, _ in _files(name) if not there.exists())


def whole(name: str) -> int:
    """How many bytes the first use of a set fetches in all, on this computer."""
    return sum(file[1] for _, file, _ in _files(name))


def said(name: str) -> str:
    """How far the first use of a set has come, for an answer that says to wait. Nothing when all of it is there."""
    left = missing(name)
    if not left:
        return ""
    return (f"The first time it fetches {_list()['sets'][name]['what']}, {_mb(whole(name))} once, and {_mb(whole(name) - left)} are here. "
            "It is kept, and after that it works without a network")


def _mb(count: int) -> str:
    return f"{round(count / 1e6)} MB"


def _part(file: tuple[str, int, str]) -> Path:
    return _home() / f".{file[2][:16]}.part"


def _got(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


@contextmanager
def _alone() -> Iterator[None]:
    """Only one process fetches at a time. The system ends the hold with its holder."""
    try:
        _home().mkdir(parents=True, exist_ok=True)
        held = (_home() / ".lock").open("w")
    except OSError as no:
        raise NoRoom(_home(), type(no).__name__) from None
    with held:
        try:
            import fcntl
            fcntl.flock(held, fcntl.LOCK_EX)
        except ImportError:
            pass
        yield


def _fetch(file: tuple[str, int, str]) -> Path:
    """One file as it was listed, with what an earlier try has left of it."""
    url, size, digest = file
    part, why = _part(file), ""
    for again in range(TRIES):
        if again:
            time.sleep(2 * again)
        have = _got(part)
        if have > size:
            part.unlink()
            have = 0
        try:
            if have < size:
                asked = urllib.request.Request(url, headers={"User-Agent": "OpenClips/engines", **({"Range": f"bytes={have}-"} if have else {})})
                with urllib.request.urlopen(asked, timeout=60) as told, part.open("ab" if have and told.status == 206 else "wb") as out:
                    while chunk := told.read(CHUNK):
                        out.write(chunk)
        except OSError as no:   # no line, a refusal, or a transfer that broke off
            why = f"{type(no).__name__}: {no}"
            continue
        with part.open("rb") as whole_:
            if hashlib.file_digest(whole_, "sha256").hexdigest() == digest:
                return part
        why = "the file that came is not the one that was listed"
        if _got(part) >= size:
            part.unlink()
    raise NotHere(why[:300])


def _unpack(wheel: Path, there: Path) -> None:
    held = there.with_name(f".{there.name}.{os.getpid()}")
    shutil.rmtree(held, ignore_errors=True)
    with zipfile.ZipFile(wheel) as packed:
        packed.extractall(held)
    held.replace(there)
    wheel.unlink()


def ready(name: str) -> Path:
    """The folder of the model of a set, once all of the set is here. It is fetched when it is not, and its programs can be
    imported after this."""
    if why := unfit(name):
        raise Unfit(why)
    if any(not there.exists() for there, _, _ in _files(name)):
        with _alone():
            left = missing(name)
            if (free := shutil.disk_usage(_home()).free) < left * 2 + SPARE:
                raise NotHere(f"the disk has {_mb(free)} free, and this needs {_mb(left * 2 + SPARE)}")
            for there, file, wheel in _files(name):
                if there.exists():
                    continue
                got = _fetch(file)
                there.parent.mkdir(parents=True, exist_ok=True)
                _unpack(got, there) if wheel else shutil.move(got, there)   # the two can lie on two disks
    for there, _, wheel in _files(name):
        if wheel and str(there) not in sys.path:
            sys.path.insert(0, str(there))
    if unused := _list()["sets"][name].get("unused"):   # at the end of the path, so that a real one comes first
        empty = _home() / "empty"
        empty.mkdir(parents=True, exist_ok=True)
        for one in unused:
            (empty / f"{one}.py").touch()
        if str(empty) not in sys.path:
            sys.path.append(str(empty))
    importlib.invalidate_caches()
    return _folder(name)
