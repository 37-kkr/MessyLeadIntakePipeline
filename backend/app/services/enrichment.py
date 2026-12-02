"""Live external DNS/MX and HTTP website enrichment with SSRF protection."""

from __future__ import annotations

from html.parser import HTMLParser
import ipaddress
import re
import socket
from urllib.parse import urljoin, urlparse

import dns.asyncresolver
import dns.exception
import dns.resolver
import httpx

from ..config import Settings, get_settings
from ..schemas import EnrichmentResult, ExtractedLead

FREE_EMAIL_DOMAINS: frozenset[str] = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "yahoo.com",
        "yahoo.co.in",
        "yahoo.co.uk",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "msn.com",
        "icloud.com",
        "me.com",
        "mac.com",
        "aol.com",
        "proton.me",
        "protonmail.com",
        "pm.me",
        "zoho.com",
        "yandex.com",
        "mail.com",
        "gmx.com",
        "gmx.net",
        "tutanota.com",
        "fastmail.com",
        "hey.com",
        "rediffmail.com",
    }
)

BLOCKED_DOMAIN_SUFFIXES = (
    ".local",
    ".localhost",
    ".internal",
    ".lan",
    ".home",
    ".corp",
    ".arpa",
)

DOMAIN_LABEL_RE = re.compile(
    r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$"
)

MAX_HTML_BYTES = 65_536
MAX_REDIRECTS = 3


class _TitleParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._in_title = False
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag.lower() == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._chunks.append(data)

    @property
    def title(self) -> str | None:
        joined = " ".join("".join(self._chunks).split()).strip()
        return joined[:200] if joined else None


def is_safe_public_hostname(hostname: str) -> tuple[bool, str | None]:
    """Validate hostname syntax and reject IP literals or internal/reserved names."""
    host = hostname.strip().lower().rstrip(".")
    if not host:
        return False, "Empty hostname."
    if host == "localhost" or any(host.endswith(suf) for suf in BLOCKED_DOMAIN_SUFFIXES):
        return False, f"Blocked internal/reserved hostname: {host}"
    try:
        ipaddress.ip_address(host.strip("[]"))
        return False, f"Direct IP addresses are not allowed: {host}"
    except ValueError:
        pass
    if not DOMAIN_LABEL_RE.match(host):
        return False, f"Invalid domain format: {host}"
    return True, None


def _is_ip_globally_routable(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return not (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


async def _resolve_and_verify_public_ips(hostname: str, timeout: float) -> tuple[bool, list[str], str | None]:
    """Resolve hostname via DNS A/AAAA and reject any private or non-routable IP."""
    resolver = dns.asyncresolver.Resolver()
    resolver.lifetime = timeout
    resolver.timeout = min(timeout, 3.0)
    ips: list[str] = []

    for rdtype in ("A", "AAAA"):
        try:
            answers = await resolver.resolve(hostname, rdtype)
            for rdata in answers:
                ip_text = rdata.to_text()
                if not _is_ip_globally_routable(ip_text):
                    return False, [], f"Blocked non-public IP resolved for {hostname}: {ip_text}"
                ips.append(ip_text)
        except (dns.resolver.NoAnswer, dns.resolver.NXDOMAIN, dns.resolver.NoNameservers):
            continue
        except dns.exception.DNSException as exc:
            return False, [], f"DNS resolution failed for {hostname}: {type(exc).__name__}"

    if not ips:
        # Fallback check via stdlib getaddrinfo only if dnspython returned nothing
        try:
            infos = socket.getaddrinfo(hostname, None)
            for info in infos:
                ip_text = info[4][0]
                if not _is_ip_globally_routable(ip_text):
                    return False, [], f"Blocked non-public IP resolved for {hostname}: {ip_text}"
                ips.append(ip_text)
        except socket.gaierror:
            return False, [], f"Domain does not resolve (NXDOMAIN): {hostname}"

    return True, ips, None


async def check_domain_dns_mx(domain: str, timeout: float) -> tuple[bool, list[str]]:
    """Verify whether domain has valid DNS/MX records."""
    errors: list[str] = []
    ok, reason = is_safe_public_hostname(domain)
    if not ok:
        return False, [reason or f"Invalid domain: {domain}"]

    resolver = dns.asyncresolver.Resolver()
    resolver.lifetime = timeout
    resolver.timeout = min(timeout, 3.0)

    has_mx = False
    try:
        mx_answers = await resolver.resolve(domain, "MX")
        has_mx = len(mx_answers) > 0
    except dns.resolver.NXDOMAIN:
        return False, [f"DNS lookup failed for {domain}: domain does not exist (NXDOMAIN)."]
    except dns.resolver.NoAnswer:
        errors.append(f"No MX record found for {domain}; checking A/AAAA records.")
    except dns.resolver.NoNameservers:
        return False, [f"No nameservers reachable for {domain}."]
    except dns.exception.Timeout:
        return False, [f"DNS/MX lookup timed out for {domain}."]
    except dns.exception.DNSException as exc:
        return False, [f"DNS/MX lookup error for {domain}: {type(exc).__name__}."]

    routable, ips, ip_err = await _resolve_and_verify_public_ips(domain, timeout)
    if ip_err:
        errors.append(ip_err)

    if has_mx:
        return True, errors
    if routable and ips:
        return True, errors
    return False, errors


async def check_website_live(
    domain: str,
    timeout: float,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> tuple[bool, int | None, str | None, list[str]]:
    """Perform a bounded, SSRF-safe live HTTP GET check against the domain."""
    errors: list[str] = []
    ok, reason = is_safe_public_hostname(domain)
    if not ok:
        return False, None, None, [reason or f"Unsafe domain: {domain}"]

    routable, _ips, ip_err = await _resolve_and_verify_public_ips(domain, timeout)
    if not routable:
        return False, None, None, [ip_err or f"Domain {domain} did not resolve to a public IP."]

    headers = {
        "User-Agent": "LeadTriageBot/1.0 (+https://github.com/lead-triage-pipeline)",
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
    }

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient()
    try:
        for scheme in ("https", "http"):
            current_url = f"{scheme}://{domain}/"
            try:
                for _hop in range(MAX_REDIRECTS + 1):
                    parsed = urlparse(current_url)
                    if parsed.scheme not in ("http", "https") or not parsed.hostname:
                        errors.append(f"Blocked invalid redirect target: {current_url}")
                        return False, None, None, errors
                    hop_ok, hop_reason = is_safe_public_hostname(parsed.hostname)
                    if not hop_ok:
                        errors.append(hop_reason or f"Blocked redirect host: {parsed.hostname}")
                        return False, None, None, errors
                    hop_routable, _, hop_ip_err = await _resolve_and_verify_public_ips(parsed.hostname, timeout)
                    if not hop_routable:
                        errors.append(hop_ip_err or f"Blocked non-public redirect IP for {parsed.hostname}")
                        return False, None, None, errors

                    async with client.stream(
                        "GET",
                        current_url,
                        headers=headers,
                        follow_redirects=False,
                        timeout=timeout,
                    ) as resp:
                        if resp.status_code in (301, 302, 303, 307, 308):
                            location = resp.headers.get("location")
                            if not location:
                                return True, resp.status_code, None, errors
                            current_url = urljoin(current_url, location)
                            continue

                        chunks: list[bytes] = []
                        total = 0
                        async for chunk in resp.aiter_bytes():
                            chunks.append(chunk)
                            total += len(chunk)
                            if total >= MAX_HTML_BYTES:
                                break
                        raw_html = b"".join(chunks).decode("utf-8", errors="ignore")
                        parser = _TitleParser()
                        parser.feed(raw_html)
                        is_live = 200 <= resp.status_code < 400
                        if not is_live:
                            errors.append(f"Website {domain} returned HTTP {resp.status_code}.")
                        return is_live, resp.status_code, parser.title, errors

                errors.append(f"Too many redirects checking {domain}.")
                return False, None, None, errors
            except httpx.TimeoutException:
                errors.append(f"HTTP check timed out for {scheme}://{domain} after {timeout:.1f}s.")
            except httpx.RequestError as exc:
                errors.append(f"HTTP connection error for {scheme}://{domain}: {type(exc).__name__}.")
        return False, None, None, errors
    finally:
        if owns_client:
            await client.aclose()


def extract_email_domain(email: str | None) -> str | None:
    if not email or "@" not in email:
        return None
    parts = email.rsplit("@", 1)
    domain = parts[1].strip().lower().rstrip(".")
    return domain or None


async def enrich_lead(
    extracted: ExtractedLead,
    *,
    settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> EnrichmentResult:
    """Run live DNS/MX and company website checks with graceful degradation."""
    cfg = settings or get_settings()
    timeout = cfg.enrichment_timeout_seconds
    errors: list[str] = []

    email_domain = extract_email_domain(extracted.email)
    is_free_email = bool(email_domain and email_domain in FREE_EMAIL_DOMAINS)

    # Choose domain for DNS verification: prefer email domain when available, else company_domain.
    dns_target = email_domain or extracted.company_domain
    domain_valid = False
    if dns_target:
        domain_valid, dns_errors = await check_domain_dns_mx(dns_target, timeout)
        errors.extend(dns_errors)
    else:
        errors.append("No email or company domain available for DNS verification.")

    # Choose domain for website check: explicit company_domain, or non-free email domain.
    website_target = extracted.company_domain or (email_domain if (email_domain and not is_free_email) else None)
    website_live = False
    website_status_code: int | None = None
    website_title: str | None = None

    if website_target and website_target not in FREE_EMAIL_DOMAINS:
        website_live, website_status_code, website_title, web_errors = await check_website_live(
            website_target,
            timeout,
            http_client=http_client,
        )
        errors.extend(web_errors)
    elif is_free_email and not extracted.company_domain:
        errors.append(f"Skipped company website check for free email domain ({email_domain}).")

    return EnrichmentResult(
        domain_valid=domain_valid,
        is_free_email=is_free_email,
        website_live=website_live,
        website_status_code=website_status_code,
        website_title=website_title,
        enrichment_errors=errors,
    )
