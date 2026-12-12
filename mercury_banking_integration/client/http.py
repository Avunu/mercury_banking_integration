# Copyright (c) 2026, Avunu LLC and contributors
# For license information, please see license.txt

"""HTTP transport for the Mercury API: auth, retries, backoff, error mapping.

Retry conduct mirrors the official mercury-go SDK: retry connection errors,
408, 429, and 5xx always; retry 409 only when ``retry_on_conflict`` is true
(money-movement calls pass ``False`` so an idempotency-key replay surfaces as
:class:`~mercury_banking_integration.client.errors.MercuryConflictError` instead of
being retried). Honors ``Retry-After-Ms``/``Retry-After`` and the SDK's
``x-should-retry`` override header.

With ``ipv4_only``, the session connects to Mercury over IPv4 alone: its API
answers on IPv4 and IPv6, and a server whose allow-listed address is IPv4 must
not reach it from an IPv6 address instead. Only this transport's session is
affected, never the process's other connections.

This module is frappe-free by design.
"""

from __future__ import annotations

import random
import socket
import time
from typing import Any, cast

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import ConnectTimeoutError, NameResolutionError, NewConnectionError

from mercury_banking_integration.client.errors import (
	MercuryConnectionError,
	error_for_response,
)

PRODUCTION_BASE_URL = "https://api.mercury.com/api/v1/"
SANDBOX_BASE_URL = "https://api-sandbox.mercury.com/api/v1/"

ALWAYS_RETRY_STATUSES = frozenset({408, 429})
DEFAULT_TIMEOUT = 30.0
DEFAULT_MAX_RETRIES = 3
BACKOFF_BASE_SECONDS = 0.5
BACKOFF_MAX_SECONDS = 30.0


def _retry_delay(response: requests.Response | None, attempt: int) -> float:
	"""Delay before the next attempt, honoring Retry-After(-Ms) when present."""
	if response is not None:
		retry_after_ms = response.headers.get("Retry-After-Ms")
		if retry_after_ms:
			try:
				return max(0.0, float(retry_after_ms) / 1000.0)
			except ValueError:
				pass
		retry_after = response.headers.get("Retry-After")
		if retry_after:
			try:
				return max(0.0, float(retry_after))
			except ValueError:
				pass
	delay = min(BACKOFF_MAX_SECONDS, BACKOFF_BASE_SECONDS * (2**attempt))
	return delay * (0.75 + random.random() * 0.5)  # jitter


def _connect_ipv4(
	host: str,
	port: int,
	timeout: object,
	source_address: tuple[str, int] | None,
	socket_options: list[tuple[int, int, int | bytes]] | None,
) -> socket.socket:
	"""``socket.create_connection`` over the host's IPv4 addresses only."""
	last_error: OSError | None = None
	for family, socktype, proto, _canonname, address in socket.getaddrinfo(
		host, port, socket.AF_INET, socket.SOCK_STREAM
	):
		sock = socket.socket(family, socktype, proto)
		try:
			for option in socket_options or ():
				sock.setsockopt(*option)
			# urllib3 passes a float, None, or its own "default" sentinel.
			if timeout is None or isinstance(timeout, int | float):
				sock.settimeout(timeout)
			if source_address:
				sock.bind(source_address)
			sock.connect(address)
		except OSError as exc:
			sock.close()
			last_error = exc
			continue
		return sock
	raise last_error or OSError(f"{host} has no IPv4 address")


def _new_ipv4_conn(conn: HTTPConnection) -> socket.socket:
	"""urllib3's ``_new_conn``, with its error mapping, over IPv4 only."""
	try:
		return _connect_ipv4(conn.host, conn.port, conn.timeout, conn.source_address, conn.socket_options)
	except socket.gaierror as exc:
		raise NameResolutionError(conn.host, conn, exc) from exc
	except TimeoutError as exc:
		raise ConnectTimeoutError(
			conn, f"Connection to {conn.host} timed out. (connect timeout={conn.timeout})"
		) from exc
	except OSError as exc:
		raise NewConnectionError(conn, f"Failed to establish a new connection: {exc}") from exc


class _IPv4HTTPConnection(HTTPConnection):
	def _new_conn(self) -> socket.socket:
		return _new_ipv4_conn(self)


class _IPv4HTTPSConnection(HTTPSConnection):
	def _new_conn(self) -> socket.socket:
		return _new_ipv4_conn(self)


# urllib3 types ConnectionCls as connection protocols that exist only for type
# checkers, and which a subclass of its own HTTPConnection doesn't satisfy in name.
class _IPv4HTTPConnectionPool(HTTPConnectionPool):
	ConnectionCls = cast(Any, _IPv4HTTPConnection)


class _IPv4HTTPSConnectionPool(HTTPSConnectionPool):
	ConnectionCls = cast(Any, _IPv4HTTPSConnection)


class IPv4OnlyAdapter(HTTPAdapter):
	"""A ``requests`` adapter whose connections resolve and dial IPv4 only.

	Direct connections only: through a proxy, the proxy chooses the family.
	"""

	def init_poolmanager(self, *args: Any, **kwargs: Any) -> None:
		super().init_poolmanager(*args, **kwargs)
		# This manager's own map, not the module's shared one. urllib3 types the
		# attribute as exactly its two classes, not their subclasses.
		self.poolmanager.pool_classes_by_scheme = cast(
			Any, {"http": _IPv4HTTPConnectionPool, "https": _IPv4HTTPSConnectionPool}
		)


class MercuryTransport:
	"""Thin authenticated HTTP layer over ``requests``."""

	def __init__(
		self,
		api_token: str,
		*,
		sandbox: bool = False,
		timeout: float = DEFAULT_TIMEOUT,
		max_retries: int = DEFAULT_MAX_RETRIES,
		base_url: str | None = None,
		session: requests.Session | None = None,
		user_agent: str = "mercury_banking_integration (frappe)",
		ipv4_only: bool = False,
	) -> None:
		self.base_url = (base_url or (SANDBOX_BASE_URL if sandbox else PRODUCTION_BASE_URL)).rstrip("/") + "/"
		self.timeout = timeout
		self.max_retries = max_retries
		self.session = session or requests.Session()
		if ipv4_only:
			adapter = IPv4OnlyAdapter()
			self.session.mount("https://", adapter)
			self.session.mount("http://", adapter)
		self.session.headers.update(
			{
				"Authorization": f"Bearer {api_token}",
				"Accept": "application/json",
				"User-Agent": user_agent,
			}
		)

	def _should_retry(
		self,
		response: requests.Response,
		*,
		retry_on_conflict: bool,
	) -> bool:
		override = response.headers.get("x-should-retry")
		if override == "true":
			return True
		if override == "false":
			return False
		status = response.status_code
		if status in ALWAYS_RETRY_STATUSES or status >= 500:
			return True
		return status == 409 and retry_on_conflict

	def request(
		self,
		method: str,
		path: str,
		*,
		params: dict[str, Any] | None = None,
		json: dict[str, Any] | None = None,
		files: dict[str, Any] | None = None,
		data: dict[str, Any] | None = None,
		retry_on_conflict: bool = True,
		raw: bool = False,
	) -> Any:
		"""Perform a request, returning parsed JSON (or bytes when ``raw``).

		Raises a mapped :class:`MercuryAPIError` subclass on HTTP errors and
		:class:`MercuryConnectionError` on network failure, after retries.
		"""
		url = self.base_url + path.lstrip("/")
		if params:
			params = {key: value for key, value in params.items() if value is not None}
		last_response: requests.Response | None = None
		last_connection_error: Exception | None = None

		for attempt in range(self.max_retries + 1):
			if attempt:
				time.sleep(_retry_delay(last_response, attempt - 1))
			try:
				response = self.session.request(
					method,
					url,
					params=params,
					json=json,
					files=files,
					data=data,
					timeout=self.timeout,
				)
			except (requests.ConnectionError, requests.Timeout) as exc:
				last_connection_error = exc
				last_response = None
				continue

			if response.ok:
				if raw:
					return response.content
				if not response.content:
					return None
				return response.json()

			last_response = response
			last_connection_error = None
			if not self._should_retry(response, retry_on_conflict=retry_on_conflict):
				break

		if last_response is None:
			raise MercuryConnectionError(
				f"{method} {path}: connection failed after {self.max_retries + 1} attempts"
			) from last_connection_error

		retry_after_header = last_response.headers.get("Retry-After")
		raise error_for_response(
			last_response.status_code,
			last_response.text,
			method=method,
			path=path,
			request_id=last_response.headers.get("Request-Id"),
			retry_after=float(retry_after_header) if retry_after_header else None,
		)
