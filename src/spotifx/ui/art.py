"""Async in-memory album art fetcher, LRU cache, and textual-image widget factory.

CRITICAL: textual_image.widget is imported at module top level before App.run()
so its terminal graphics capability probe runs while stdout/stdin are still normal.
"""

from __future__ import annotations

import io
from collections import OrderedDict
from typing import Literal

import httpx
from PIL import Image as PILImage
from textual_image.widget import HalfcellImage, Image, SixelImage, TGPImage

AlbumArtMode = Literal["auto", "tgp", "sixel", "halfcell", "off"]
AlbumArtWidget = Image | TGPImage | SixelImage | HalfcellImage


def create_album_art_widget(
    mode: AlbumArtMode = "auto",
    *,
    widget_id: str | None = None,
    classes: str | None = None,
) -> AlbumArtWidget | None:
    """Instantiate the configured textual-image widget, or None if album art is disabled."""
    if mode == "off":
        return None
    widget_cls: type[AlbumArtWidget]
    if mode == "tgp":
        widget_cls = TGPImage
    elif mode == "sixel":
        widget_cls = SixelImage
    elif mode == "halfcell":
        widget_cls = HalfcellImage
    else:
        widget_cls = Image
    return widget_cls(id=widget_id, classes=classes)


class AlbumArtCache:
    """Async album art downloader with an in-memory PIL.Image LRU cache (never touches disk)."""

    def __init__(
        self,
        *,
        max_entries: int = 20,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._max_entries = max(1, max_entries)
        self._cache: OrderedDict[str, PILImage.Image] = OrderedDict()
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=10.0, follow_redirects=True)

    def get_cached(self, url: str) -> PILImage.Image | None:
        """Return cached image (refreshing LRU recency) if already downloaded."""
        img = self._cache.get(url)
        if img is not None:
            self._cache.move_to_end(url)
        return img

    async def fetch(self, url: str) -> PILImage.Image:
        """Fetch cover art asynchronously and decode in memory via BytesIO + Pillow."""
        cached = self.get_cached(url)
        if cached is not None:
            return cached

        response = await self._client.get(url)
        response.raise_for_status()

        with io.BytesIO(response.content) as buf, PILImage.open(buf) as decoded:
            image = decoded.convert("RGB")

        self._cache[url] = image
        self._cache.move_to_end(url)
        while len(self._cache) > self._max_entries:
            self._cache.popitem(last=False)
        return image

    def __len__(self) -> int:
        return len(self._cache)

    async def aclose(self) -> None:
        """Close the HTTP client cleanly."""
        if self._owns_client:
            await self._client.aclose()
