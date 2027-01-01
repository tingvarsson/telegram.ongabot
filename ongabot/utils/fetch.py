"""Fetch JSON from an outside service without ever raising on a failed request.

The one place for the connection pool, the attempts, status handling and JSON decoding.
Addresses, credentials and what the answer means stay with each client.
"""

import logging
from typing import Any, Collection, Mapping, Optional

import httpx


class JsonFetcher:  # pylint: disable=too-few-public-methods  # fetch() is the whole interface
    """GET JSON from one service, configured once by the client that owns it.

    Warnings go to the client's own logger, so log filters on the client keep working. Headers
    and parameters are never logged, as they carry the API keys.
    """

    def __init__(
        self,
        *,
        service: str,
        logger: logging.Logger,
        base_url: str,
        timeout: float,
        attempts: int,
        no_data_statuses: Collection[int] = (),
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        """Configure the fetcher.

        service names the service in log lines. A status in no_data_statuses means the service
        has nothing to give: it is an expected answer, so it is neither warned about nor
        retried. transport replaces the network, for tests.
        """
        self._service = service
        self._logger = logger
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._attempts = attempts
        self._no_data_statuses = frozenset(no_data_statuses)
        self._transport = transport
        # Created on first use so constructing a client never opens a connection pool.
        self._client: Optional[httpx.AsyncClient] = None

    def _http(self) -> httpx.AsyncClient:
        """Return the shared AsyncClient, creating it on first use."""
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self._timeout, transport=self._transport)
        return self._client

    async def fetch(
        self,
        path: str,
        params: Optional[Mapping[str, str]] = None,
        *,
        headers: Optional[Mapping[str, str]] = None,
        subject: Optional[str] = None,
    ) -> Optional[Any]:
        """GET a path and return decoded JSON, or None on any failure whatsoever.

        A request error or a status of 400 or above uses up an attempt. Malformed JSON is not
        retried. subject says what the request was about in log lines, and defaults to path.
        """
        url = f"{self._base_url}{path}"
        subject = subject or path

        for attempt in range(1, self._attempts + 1):
            try:
                response = await self._http().get(url, params=params, headers=headers)
            except httpx.LocalProtocolError as e:
                # Raised for a request that cannot be sent as it is. The message quotes the
                # offending header value, which can be a whole API key, so log only the type.
                self._logger.warning(
                    "%s request failed (attempt %d) for %s: %s", self._service, attempt, subject, type(e).__name__
                )
                continue
            except httpx.HTTPError as e:
                self._logger.warning("%s request failed (attempt %d) for %s: %s", self._service, attempt, subject, e)
                continue

            if response.status_code in self._no_data_statuses:
                self._logger.debug("%s has no data for %s (%d)", self._service, subject, response.status_code)
                return None
            if response.status_code >= 400:
                self._logger.warning(
                    "%s returned HTTP %d (attempt %d) for %s", self._service, response.status_code, attempt, subject
                )
                continue

            try:
                return response.json()
            except ValueError as e:
                self._logger.warning("%s returned malformed JSON for %s: %s", self._service, subject, e)
                return None

        return None
