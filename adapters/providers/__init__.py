"""The model providers: one file for each, named as the registry names the provider.

A provider file has four functions, and the gate of paid jobs (`core/jobs.py`) is their one
caller. `record` is the model's record of the registry.

    prepare(record, job) -> request             the request as it will be sent, with each bound
                                                picture as its path and fingerprint, never its bytes
    cost(record, request, usage=None) -> {usd, basis}
                                                the estimate, never low; with the provider's own
                                                usage figures, the metered cost
    submit(record, request, folder) -> handle   the paid request: sent once, never tried again.
                                                `folder` is the workspace, to read bound files from
    collect(record, handle, dest) -> {state, usage, error}
                                                reads only, so it may be tried again. `state` is
                                                `done` (the file is at `dest`), `running`, `failed`,
                                                or `uncertain`: it ran, and nobody can know what it
                                                billed, so a person settles it

`submit` raises `Refused` for a clear no, after which nothing was started and nothing is owed.
Any other fault of `submit` means that nobody knows whether the provider accepted the job. Each
provider's file names the answers that are a clear no, with their source (`CLEAR_NO`), and reads
an answer through `said_no`: what is not named there is never taken for a no.

`collect` may also answer `running` with the provider's own word for it (`said`), and `unknown`
with a state of the task that the file does not know: the gate asks again for a stated time and
then stops for a person.

A provider's file may have more functions:

    found(record, request, task) -> handle | None
                                                the handle of a task that a person found at the
                                                provider, by its own id; None for a request that
                                                is no task that anyone can look up
    weigh(record, request, folder) -> {bytes, pictures} | None
                                                how large the request is as it leaves, and what
                                                each bound picture leaves as; None when it binds
                                                nothing

    left_behind(request, sent_at, told, sent) -> [task]
                                                the tasks that came out of one request which the provider
                                                turned away as busy, by their own ids. It only reads, and
                                                raises when nobody can know

A provider that can say what a request costs before it is paid has these four together. The gate
then takes the price of an Estimate from the provider, and not from the registry:

    live_quotes([(record, request)], until) -> [{credits, usd, basis} | {why, said, refused}]
                                                the provider's price of each request, or why there
                                                is none, with `refused` when it said no to that very
                                                request. The first ones are asked first. It sends
                                                the words, no file, and never raises
    unquoted(record, request) -> str | None     why a request cannot be asked about now, found
                                                without a call: `no_key`, or `files` for a price
                                                that hangs on a file that leaves only after a yes
    price_key(record, request) -> str           the mark of the very question that is asked, under
                                                which its last live price is kept
    submit(record, request, folder, told)       as above, with the price that was approved: another
                                                price raises `PriceChanged` before anything is paid

`SPEND_NOTE` is what a person is told about the balance that pays, wherever such a price is shown.
"""
from __future__ import annotations

import json
import socket
import urllib.error
from urllib.parse import urlparse


class Refused(Exception):
    """A provider's clear no, in its own words. Nothing was started. When it only had too much to do, `sent` says what the
    request held, so that a provider that took it all the same can be found out (`left_behind`)."""
    sent: dict | None = None


class PriceChanged(Refused):
    """The service asks another price than the one that the person approved. Nothing was started.
    `price` is what it asks now, as an Estimate holds a price."""

    def __init__(self, said: str, price: dict):
        super().__init__(said)
        self.price = price


class PreSendError(Exception):
    """A failure before the paid provider request was transmitted (DNS, proxy, connect, or pre-upload). Zero spend."""


_PRE_SEND_TOKENS = (
    "connection refused",
    "tunnel connection failed",
    "proxyerror",
    "proxy error",
    "name or service not known",
    "nodename nor servname",
    "temporary failure in name resolution",
    "failed to resolve",
    "getaddrinfo failed",
    "network is unreachable",
    "host is unreachable",
    "cannot assign requested address",
)


def is_pre_send_network_error(exc: BaseException) -> bool:
    """Return True only when `exc` clearly happened before any HTTP request reached the remote host."""
    if isinstance(exc, PreSendError):
        return True
    if isinstance(exc, (ConnectionRefusedError, socket.gaierror)):
        return True
    if isinstance(exc, urllib.error.URLError) and not isinstance(exc, urllib.error.HTTPError):
        reason = getattr(exc, "reason", None)
        if isinstance(reason, (ConnectionRefusedError, socket.gaierror)):
            return True
        low = f"{exc} {reason or ''}".lower()
        return any(tok in low for tok in _PRE_SEND_TOKENS)
    low = str(exc).lower()
    return any(tok in low for tok in _PRE_SEND_TOKENS)


def may_be_billed(exc: BaseException) -> bool:
    """Whether a paid request that ended with `exc` may cost something all the same. Only a clear no, a file that was not there and a
    line that never reached the provider cost nothing: an answer that was lost, or that could not be read, was paid for."""
    return not (isinstance(exc, (Refused, FileNotFoundError)) or is_pre_send_network_error(exc))


def format_host_error(url: str, exc: BaseException, *, stage: str = "request") -> str:
    """Format a clear pre-send error naming the refused or unreachable host."""
    host = (urlparse(str(url or "")).hostname or str(url or "unknown-host")).strip()
    return f"Could not reach host `{host}` during {stage}: {type(exc).__name__}: {exc}"


def said_no(status: int, body: str, clear: dict) -> bool:
    """Whether an answer to the one request is a clear no: its status is one that the provider's
    file names (`clear`), and its body is the provider's own error object. A page of something
    between us and the provider has no such object, so it is no clear no whatever its status."""
    if status not in clear:
        return False
    try:
        error = json.loads(body).get("error")
    except (ValueError, AttributeError):
        return False
    return isinstance(error, dict) and bool(error.get("code") or error.get("status") or error.get("message"))


def read_by(request: dict) -> tuple[str | None, bool]:
    """The voice that a stored request reads its words in, by the name or the id that went out, and whether it asked for
    a cloned voice. The record of a job keeps the request, so this holds also when its plan says something else by now."""
    params = request.get("params") if isinstance(request.get("params"), dict) else {}
    named = request.get("voice_ref") if isinstance(request.get("voice_ref"), dict) else {}
    voice = named.get("id") or params.get("voiceId") or params.get("voiceName") or request.get("voice_id")
    return (str(voice) if voice else None), params.get("clone") is True
