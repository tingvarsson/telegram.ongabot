"""The thin Giphy search client: request shape, parsing and never raising."""

import json
import os
import unittest

import httpx

from ongabot.gifs.client import BASE_URL, MAX_MP4_BYTES, Gif, GiphyClient

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def _fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as file:
        return json.load(file)


async def _search(api_key, handler, query="rage quit"):
    """Search with a client whose requests are answered by handler."""
    return await GiphyClient(api_key, transport=httpx.MockTransport(handler)).search(query)


class GiphySearchTest(unittest.IsolatedAsyncioTestCase):
    async def test_parses_results_skipping_missing_and_oversized_mp4s(self):
        results = await _search("key", lambda _request: httpx.Response(200, json=_fixture("giphy_search.json")))

        self.assertEqual(
            results,
            [
                Gif("l0HlBO7eyXzSZkJri", "https://media.giphy.com/media/l0HlBO7eyXzSZkJri/giphy.mp4"),
                Gif("3o7TKSjRrfIPjeiVyM", "https://media.giphy.com/media/3o7TKSjRrfIPjeiVyM/giphy.mp4"),
            ],
        )

    async def test_sends_query_key_rating_and_limit(self):
        seen = {}

        def handler(request):
            seen["url"] = str(request.url).split("?")[0]
            seen["params"] = dict(request.url.params)
            return httpx.Response(200, json={"data": []})

        await _search("secret", handler, "abandon ship")

        self.assertEqual(seen["url"], f"{BASE_URL}/search")
        self.assertEqual(seen["params"]["q"], "abandon ship")
        self.assertEqual(seen["params"]["api_key"], "secret")
        self.assertEqual(seen["params"]["rating"], "pg-13")
        self.assertEqual(seen["params"]["limit"], "25")

    async def test_no_results_is_an_empty_list(self):
        self.assertEqual(await _search("key", lambda _r: httpx.Response(200, json={"data": []})), [])

    async def test_without_a_key_nothing_is_requested(self):
        def handler(_request):
            raise AssertionError("no request expected without an API key")

        self.assertIsNone(await _search(None, handler))

    async def test_a_failing_search_is_tried_once_and_warned_about_with_the_query(self):
        # One attempt and a short timeout, as a message is waiting on the search.
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(404, json={})

        with self.assertLogs("ongabot.gifs.client", level="WARNING") as logs:
            self.assertIsNone(await _search("secret", handler))

        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0].extensions["timeout"]["read"], 5.0)
        self.assertEqual(
            logs.output,
            ["WARNING:ongabot.gifs.client:Giphy returned HTTP 404 (attempt 1) for query='rage quit'"],
        )

    async def test_unexpected_shape_is_none(self):
        with self.assertLogs("ongabot.gifs.client", level="WARNING"):
            self.assertIsNone(await _search("key", lambda _r: httpx.Response(200, json={"data": "nope"})))

    async def test_unparseable_entries_are_skipped(self):
        payload = {"data": [{"id": "x"}, _fixture("giphy_search.json")["data"][0]]}
        results = await _search("key", lambda _r: httpx.Response(200, json=payload))
        self.assertEqual([gif.gif_id for gif in results], ["l0HlBO7eyXzSZkJri"])

    async def test_a_missing_size_is_kept(self):
        """Giphy usually sends mp4_size, but a GIF without one is not assumed to be too big."""
        entry = {"id": "nosize", "images": {"original": {"mp4": "https://media.giphy.com/nosize.mp4"}}}
        results = await _search("key", lambda _r: httpx.Response(200, json={"data": [entry]}))
        self.assertEqual(results, [Gif("nosize", "https://media.giphy.com/nosize.mp4")])

    def test_has_key(self):
        self.assertTrue(GiphyClient("key").has_key)
        self.assertFalse(GiphyClient(None).has_key)
        self.assertFalse(GiphyClient("").has_key)

    def test_size_limit_is_telegrams_url_limit(self):
        self.assertEqual(MAX_MP4_BYTES, 20 * 1024 * 1024)
