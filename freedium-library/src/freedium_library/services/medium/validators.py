from __future__ import annotations

import re
import string
from typing import TYPE_CHECKING, Any, Optional
from urllib.parse import parse_qs, urlparse

from dependency_injector.wiring import Provide
from deprecation import deprecated
from loguru import logger

from freedium_library.container import Container
from freedium_library.utils.http import URLProcessor

if TYPE_CHECKING:
    from freedium_library.utils.http import HttpxRequest

    from .api import MediumApiService


class MediumServicePathValidator:
    # Redirect/tracking hosts whose paths are resolved to a Medium URL before
    # any host check makes sense. Everything else that is not a Medium-family
    # host is a foreign claim: the hash regex would otherwise match any
    # URL containing a dash + 8-12 alnum token (marketwatch, hln.be, …) and
    # surface as "soft-blocked egress IP (403)".
    TRACKING_NETLOCS = frozenset(
        {"l.facebook.com", "webcache.googleusercontent.com", "google.com", "12ft.io", "rsci.app.link"}
    )

    # Canonical custom-publication domains, loaded from the bundled list
    # maintained alongside the static tests (medium_domains.txt) — NOT a
    # hardcoded guess. towardsdatascience.com lives in
    # non_active_medium_domains.txt (left Medium) but still serves Medium-
    # hosted content, so both files count as claimable.
    _DOMAIN_FILES = ("medium_domains.txt", "non_active_medium_domains.txt")

    @classmethod
    def _load_medium_domains(cls) -> frozenset[str]:
        import os

        base = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
        domains: set[str] = {"medium.com", "link.medium.com"}
        for filename in cls._DOMAIN_FILES:
            try:
                with open(os.path.join(base, filename), "r") as f:
                    domains.update(line.strip().lower() for line in f if line.strip())
            except OSError as exc:
                logger.warning(f"Failed to load {filename}: {exc!r}")
        return frozenset(domains)

    def __init__(
        self,
        api_service: MediumApiService,
    ):
        self.api_service = api_service
        self.hash_validator = _MediumServiceHashesValidator()
        self.url_validator = _MediumServiceURLValidator(
            self.api_service, self.hash_validator
        )
        self._medium_domains = self._load_medium_domains()

    def _is_foreign_host(self, path: str) -> bool:
        parsed = urlparse(path)
        netloc = parsed.netloc
        if not netloc:
            # Bare post-id / hash, not a URL.
            return False
        netloc = URLProcessor.un_wwwify(netloc).lower()
        if netloc in self.TRACKING_NETLOCS:
            return False
        if (
            netloc in self._medium_domains
            or netloc.endswith(".medium.com")
            or netloc.endswith(".blog.google")
        ):
            return False
        return True

    def is_valid(self, path: str) -> bool:
        if self._is_foreign_host(path):
            return False
        return self.url_validator.is_valid(path) or bool(
            self.hash_validator.extract_hashes(path)
        )

    async def ais_valid(self, path: str) -> bool:
        if self._is_foreign_host(path):
            return False
        url_valid = await self.url_validator.ais_valid(path)
        return url_valid or bool(self.hash_validator.extract_hashes(path))

    def extract_post_id(self, path: str) -> str | None:
        """
        Extract the Medium post ID from a path (URL or direct ID).

        Returns:
            The post ID if found, None otherwise.
        """
        # First try to extract hash directly
        hashes = self.hash_validator.extract_hashes(path)
        if hashes:
            return hashes[-1]  # Return the last match (most specific)
        return None

    async def aextract_post_id(self, path: str) -> str | None:
        """
        Asynchronously extract the Medium post ID from a path (URL or direct ID).

        Returns:
            The post ID if found, None otherwise.
        """
        # Try URL resolution first
        try:
            resolved = await self.url_validator.resolve_medium_url(path)
            if resolved:
                return resolved
        except Exception:
            # Not a URL, will try hash extraction
            pass

        # Fallback to direct hash extraction
        hashes = self.hash_validator.extract_hashes(path)
        if hashes:
            return hashes[-1]
        return None


class _MediumServiceURLValidator:
    def __init__(
        self,
        api_service: MediumApiService,
        hash_validator: _MediumServiceHashesValidator,
        request: HttpxRequest = Provide[Container.request],
    ):
        self.api_service = api_service
        self.request = request
        self.hash_validator = hash_validator

    def is_valid(self, url: str | URLProcessor) -> bool: ...

    async def ais_valid(self, url: str) -> bool:
        """Asynchronously validate if a string is a valid Medium URL."""
        try:
            resolved = await self.resolve_medium_url(url)
            return resolved is not None
        except Exception:
            # Not a valid URL, will be checked as a hash later
            return False

    @staticmethod
    def _is_medium_family_host(netloc: str) -> bool:
        """Medium-family hosts where slug-guessing a post id is plausible."""
        return (
            netloc == "medium.com"
            or netloc.endswith(".medium.com")
            or netloc == "towardsdatascience.com"
            or netloc.endswith(".towardsdatascience.com")
            or netloc == "blog.google"
            or netloc.endswith(".blog.google")
        )

    def _get_short_link_request_params(
        self, short_url_id: str
    ) -> tuple[str, dict[str, Any]]:
        req_url = f"https://rsci.app.link/{short_url_id}"
        req_headers = {
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/83.0.4103.116 Safari/537.36"
        }  # TODO: use random user agent generator library
        return req_url, {"headers": req_headers, "follow_redirects": False}

    async def resolve_medium_url(self, url: str) -> Optional[str]:
        logger.debug(f"Trying resolve {url=}")
        parsed_url = urlparse(url)
        parsed_netloc = URLProcessor.un_wwwify(parsed_url.netloc)

        # Unsupported publications should never be resolved as Medium
        if (
            parsed_netloc == "wsj.com"
            or parsed_netloc.endswith(".wsj.com")
            or parsed_netloc == "substack.com"
            or parsed_netloc.endswith(".substack.com")
            or parsed_netloc == "wired.com"
            or parsed_netloc.endswith(".wired.com")
        ):
            return None

        if parsed_url.path.startswith("/p/"):  # TODO: add more information
            logger.debug("URL is Medium 'mobile' link")
            post_id = parsed_url.path.rsplit("/p/")[1]

        elif parsed_netloc == "l.facebook.com" and parsed_url.path.startswith("/l.php"):
            logger.debug("URL seems like is Facebook redirect (tracking) link")

            parsed_query = parse_qs(parsed_url.query)
            if parsed_query.get("u") and len(parsed_query["u"]) == 1:
                post_url = parsed_query["u"][0]
                return await self.resolve_medium_url(post_url)

            logger.debug("...but we get fucked up...")
            return None

        elif (
            parsed_netloc == "webcache.googleusercontent.com"
            and parsed_url.path.startswith("/search")
        ):  # TODO: is'n it deprecated? https://www.seozoom.com/google-cache/
            logger.debug("URL seems like is Google Web Archive page link")

            parsed_query = parse_qs(parsed_url.query)
            if parsed_query.get("q") and len(parsed_query["q"]) == 1:
                post_url = parsed_query["q"][0].removeprefix("cache:")
                return await self.resolve_medium_url(post_url)

            logger.debug("...but we get fucked up...")
            return None

        elif parsed_netloc == "google.com" and parsed_url.path.startswith("/url"):
            logger.debug("URL seems like is Google redirect (tracking) link")

            parsed_query = parse_qs(parsed_url.query)
            if parsed_query.get("url") and len(parsed_query["url"]) == 1:
                logger.debug("..and we got 'url' passed param. Make resolve them....")
                post_url = parsed_query["url"][0]
                return await self.resolve_medium_url(post_url)
            elif parsed_query.get("q") and len(parsed_query["q"]) == 1:
                logger.debug("..and we got 'q' passed param. Make resolve them....")
                post_url = parsed_query["q"][0]
                return await self.resolve_medium_url(post_url)

            logger.debug("...but we get fucked up...")
            return None

        elif parsed_netloc == "12ft.io":
            logger.debug("URL seems like is from our partner named 12ft.io")

            parsed_query = parse_qs(parsed_url.query)
            if parsed_query.get("q") and len(parsed_query["q"]) == 1:
                logger.debug("..and we got 'q' passed param. Make resolve them....")
                post_url = parsed_query["q"][0]
                return await self.resolve_medium_url(post_url)

            logger.debug("...but we get fucked up...")
            return None

        elif parsed_url.path.startswith("/m/global-identity-2"):
            logger.debug(
                "URL seems like is Medium redirect (tracking) link. Possibly from email subscription"
            )

            parsed_query = parse_qs(parsed_url.query)
            if (
                parsed_query.get("redirectUrl")
                and len(parsed_query["redirectUrl"]) == 1
            ):
                logger.debug(
                    "..and we got 'redirectUrl' passed param. Make resolve them...."
                )
                post_url = parsed_query["redirectUrl"][0]
                return await self.resolve_medium_url(post_url)

            logger.debug("...but we get fucked up...")
            return None

        elif parsed_netloc == "link.medium.com":
            logger.debug(
                "URL seems like is Medium short (SHORT) redirect (tracking) link. Make resolve them..."
            )
            short_url_id = parsed_url.path.removeprefix("/")
            post_url = await self.aresolve_medium_short_link(short_url_id)
            return await self.resolve_medium_url(post_url)

        else:
            logger.debug(
                "We can't determine the URL type. Let's just try to extract the post_id..."
            )
            # The slug-guessing fallback only makes sense for Medium-family
            # hosts — a marketwatch/hln.be slug ending in a hex-ish token
            # would otherwise pass the hash check, get claimed by Medium,
            # and surface as "soft-blocked egress IP (403)". Non-medium hosts
            # fall through to other services or the 422 fallthrough.
            if not self._is_medium_family_host(parsed_netloc):
                return None
            post_url = parsed_url.path.split("/")[-1]
            post_id = post_url.split("-")[-1]

        if not self.hash_validator.is_valid(post_id):
            logger.warning(f"...but hoops, that's invalid post_id: {post_id}")
            return None

        return post_id

    def resolve_medium_short_link(self, short_url_id: str) -> str:
        req_url, params = self._get_short_link_request_params(short_url_id)
        response = self.request.get(req_url, **params)
        return response.headers["Location"]

    async def aresolve_medium_short_link(self, short_url_id: str) -> str:
        req_url, params = self._get_short_link_request_params(short_url_id)
        response = await self.request.aget(req_url, **params)
        return response.headers["Location"]


class _MediumServiceHashesValidator:
    VALID_ID_CHARS = set(string.ascii_letters + string.digits)

    def is_valid(self, path: str) -> bool:
        return bool(self.extract_hashes(path))

    @deprecated(details="Use is_valid instead")
    def is_valid_old(self, hex_string: str) -> bool:
        # Check if the string is a valid hexadecimal string
        for char in hex_string:
            if char not in self.VALID_ID_CHARS:
                return False

        # Unfortunately, this logic doesn't works correctly sometimes, because
        # there is some unique URLs that are has only digits, like this:
        # https://valeman.medium.com/python-vs-r-for-time-series-forecasting-395390432598

        # Check if the string contains only lowercase hexadecimal characters
        # if not hex_string.islower():
        #     return False

        # Check if the length of the string is correct for a hexadecimal string (e.g., 10, 11 or 12 characters)
        if len(hex_string) not in range(8, 12 + 1):
            return False

        return True

    def extract_hashes(self, path: str) -> list[str]:
        logger.debug(f"Extracting hashes from path: {path}")
        if not path:
            return []

        # we ignore ? symbols, because they can be in the end of the path right before the query params
        logger.trace("Stage 1: finding hashes preceded by '-'")
        match = re.findall(r"-(\b[a-fA-F0-9]{8,12}\b)\??", path)
        if not match:
            logger.trace("Stage 2: finding hashes without '-'")
            match = re.findall(r"(\b[a-fA-F0-9]{8,12}\b)\??", path)

        return match if match else []
