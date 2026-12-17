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

A provider's file may have two more functions:

    found(record, request, task) -> handle | None
                                                the handle of a task that a person found at the
                                                provider, by its own id; None for a request that
                                                is no task that anyone can look up
    weigh(record, request, folder) -> {bytes, pictures} | None
                                                how large the request is as it leaves, and what
                                                each bound picture leaves as; None when it binds
                                                nothing
"""
from __future__ import annotations

import json
import socket
import urllib.error
from urllib.parse import urlparse


class Refused(Exception):
    """A provider's clear no, in its own words. Nothing was started."""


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
