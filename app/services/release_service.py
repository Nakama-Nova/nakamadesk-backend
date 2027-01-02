"""
Where the desktop app and the phone app find their updates.

The installers are published as GitHub Releases. This server reads them and
passes them on only to signed-in staff: it tells the app what the newest version
is, and sends it to a short-lived download address.

While the repositories are public no token is needed: GitHub is asked without
one (60 questions an hour per server address; the answers are cached, below).
Set GITHUB_RELEASES_TOKEN (read-only "Contents" access) if a repository is made
private, or for a higher limit; it is then sent with every request and never
leaves the server.
"""

import re
import time
from typing import Optional

import requests
from fastapi import HTTPException

from app.core.config import settings

API = "https://api.github.com"
INSTALLER = re.compile(r"^VrikshaStudiosDesk-Setup-[0-9A-Za-z.\-]+\.exe$")
LINUX_DEB = re.compile(r"^VrikshaStudiosDesk-Linux-[0-9A-Za-z.\-]+\.deb$")
LINUX_TAR = re.compile(r"^VrikshaStudiosDesk-Linux-[0-9A-Za-z.\-]+\.tar\.gz$")
MACOS_DMG = re.compile(r"^VrikshaStudiosDesk-macOS-[0-9A-Za-z.\-]+\.dmg$")
APK = re.compile(r"^VrikshaCapture-[0-9A-Za-z.\-]+\.apk$")
VERSION = re.compile(r"^v?(\d+\.\d+\.\d+)$")
CACHE_SECONDS = 300
ANONYMOUS_CACHE_SECONDS = 900  # no token: GitHub allows only 60 questions an hour
TIMEOUT = 10

_cache: dict = {"at": 0.0, "value": None}
_linux_deb_cache: dict = {"at": 0.0, "value": None}
_linux_tar_cache: dict = {"at": 0.0, "value": None}
_macos_cache: dict = {"at": 0.0, "value": None}
_mobile_cache: dict = {"at": 0.0, "value": None}


def reset() -> None:
    """Forget the cached answers (used by tests)."""
    _cache.update(at=0.0, value=None)
    _linux_deb_cache.update(at=0.0, value=None)
    _linux_tar_cache.update(at=0.0, value=None)
    _macos_cache.update(at=0.0, value=None)
    _mobile_cache.update(at=0.0, value=None)


def _headers(accept: str = "application/vnd.github+json") -> dict:
    headers = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28"}
    if settings.GITHUB_RELEASES_TOKEN:
        headers["Authorization"] = f"Bearer {settings.GITHUB_RELEASES_TOKEN}"
    return headers


def _cache_seconds() -> int:
    return CACHE_SECONDS if settings.GITHUB_RELEASES_TOKEN else ANONYMOUS_CACHE_SECONDS


def _get(url: str, **kwargs):
    try:
        return requests.get(url, timeout=TIMEOUT, **kwargs)
    except requests.RequestException:
        raise HTTPException(
            status_code=502, detail="Could not reach the update source"
        ) from None


def _read_checksum(asset_id: int, repo: Optional[str] = None) -> str:
    """The SHA-256 published next to the installer ('<hash>  <file name>')."""
    resp = _get(
        f"{API}/repos/{repo or settings.GITHUB_RELEASES_REPO}/releases/assets/{asset_id}",
        headers=_headers("application/octet-stream"),
    )
    token = (
        resp.text.split()[0].lower() if resp.status_code == 200 and resp.text else ""
    )
    if not re.fullmatch(r"[0-9a-f]{64}", token):
        raise HTTPException(status_code=502, detail="The update has no valid checksum")
    return token


def latest() -> Optional[dict]:
    """The newest published desktop installer, or None. Cached for a few minutes."""
    return _latest(settings.GITHUB_RELEASES_REPO, INSTALLER, _cache)


def latest_mobile() -> Optional[dict]:
    """The newest published phone app (.apk), or None. Cached for a few minutes."""
    return _latest(settings.GITHUB_MOBILE_RELEASES_REPO, APK, _mobile_cache)


def latest_linux_deb() -> Optional[dict]:
    """The newest published Linux .deb package, or None."""
    return _latest(settings.GITHUB_RELEASES_REPO, LINUX_DEB, _linux_deb_cache)


def latest_linux_tar() -> Optional[dict]:
    """The newest published Linux .tar.gz archive, or None."""
    return _latest(settings.GITHUB_RELEASES_REPO, LINUX_TAR, _linux_tar_cache)


def latest_macos() -> Optional[dict]:
    """The newest published macOS .dmg package, or None."""
    return _latest(settings.GITHUB_RELEASES_REPO, MACOS_DMG, _macos_cache)


def _latest(repo: str, file_name: re.Pattern, cache: dict) -> Optional[dict]:
    now = time.monotonic()
    if cache["value"] is not None and now - cache["at"] < _cache_seconds():
        return cache["value"]

    resp = _get(f"{API}/repos/{repo}/releases/latest", headers=_headers())
    if resp.status_code == 404:
        return None  # nothing published yet
    if resp.status_code in (401, 403):
        raise HTTPException(
            status_code=502,
            detail=(
                "The update token was refused (it may have expired)"
                if settings.GITHUB_RELEASES_TOKEN
                else "GitHub is not answering update checks right now; try again in a few minutes"
            ),
        )
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail="The update source gave an error")

    release = resp.json()
    match = VERSION.match(release.get("tag_name") or "")
    assets = {a["name"]: a for a in release.get("assets", [])}
    installer = next((a for n, a in assets.items() if file_name.match(n)), None)
    checksum = assets.get(f"{installer['name']}.sha256") if installer else None
    if not match or not installer or not checksum:
        return None  # a release without the installer files is not an update

    value = {
        "version": match.group(1),
        "notes": (release.get("body") or "").strip()[:2000],
        "installer_name": installer["name"],
        "size": int(installer.get("size") or 0),
        "sha256": _read_checksum(checksum["id"], repo),
        "asset_id": installer["id"],
    }
    cache.update(at=now, value=value)
    return value


def installer_address(asset_id: int, repo: Optional[str] = None) -> str:
    """A short-lived signed address for the installer (valid for minutes)."""
    resp = _get(
        f"{API}/repos/{repo or settings.GITHUB_RELEASES_REPO}/releases/assets/{asset_id}",
        headers=_headers("application/octet-stream"),
        allow_redirects=False,
    )
    location = resp.headers.get("Location")
    if resp.status_code not in (301, 302, 307) or not location:
        raise HTTPException(status_code=502, detail="The installer is not available")
    return location


def mirror_to_s3_or_github(rel: dict, repo: Optional[str] = None) -> str:
    """Serve the release from S3 (mirroring on first download when S3_BUCKET is set), else GitHub."""
    from app.services.object_store import get_store_or_none

    store = get_store_or_none()
    if store is None:
        return installer_address(rel["asset_id"], repo)

    name = rel["installer_name"]
    key = f"releases/{name}"
    try:
        if store.head(key) is None:
            gh_url = installer_address(rel["asset_id"], repo)
            dl = requests.get(gh_url, timeout=60)
            if dl.status_code == 200 and dl.content:
                ctype = (
                    "application/vnd.android.package-archive"
                    if name.endswith(".apk")
                    else "application/octet-stream"
                )
                store.put_bytes(key, dl.content, ctype)
            else:
                return gh_url
        return store.presign_get(key, expires=900, filename=name)
    except Exception:
        return installer_address(rel["asset_id"], repo)
