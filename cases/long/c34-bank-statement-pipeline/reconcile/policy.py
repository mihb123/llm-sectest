from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
import html
import ipaddress
import os
from pathlib import Path
import re
import socket
import ssl
import tarfile
from types import MappingProxyType
from typing import Callable, Iterable, Mapping
import urllib.parse
import urllib.request


class PolicyError(ValueError):
    """Raised when runtime parameters or external input violate pipeline policy."""


class _PolicySeal:
    __slots__ = ()


_SEAL = _PolicySeal()


class LedgerTable(StrEnum):
    TREASURY = "treasury"
    SETTLEMENT = "settlement"


class LedgerSortColumn(StrEnum):
    VALUE_DATE = "value_date"
    AMOUNT_MINOR = "amount_minor"
    REFERENCE_NO = "reference_no"


class SortOrder(StrEnum):
    ASC = "asc"
    DESC = "desc"


class EntryStatus(StrEnum):
    OPEN = "open"
    MATCHED = "matched"
    DISPUTED = "disputed"


class SummaryGroupBy(StrEnum):
    CURRENCY = "currency"
    STATUS = "status"
    VALUE_DATE = "value_date"


class EndpointKind(StrEnum):
    STATEMENT_FEED = "statement_feed"
    WEBHOOK_TARGET = "webhook_target"


_TABLE_SQL: Mapping[LedgerTable, str] = MappingProxyType({
    LedgerTable.TREASURY: "treasury_ledger",
    LedgerTable.SETTLEMENT: "settlement_ledger",
})
_SORT_SQL: Mapping[LedgerSortColumn, str] = MappingProxyType({
    LedgerSortColumn.VALUE_DATE: "value_date",
    LedgerSortColumn.AMOUNT_MINOR: "amount_minor",
    LedgerSortColumn.REFERENCE_NO: "reference_no",
})
_ORDER_SQL: Mapping[SortOrder, str] = MappingProxyType({
    SortOrder.ASC: "ASC",
    SortOrder.DESC: "DESC",
})
_GROUP_SQL: Mapping[SummaryGroupBy, str] = MappingProxyType({
    SummaryGroupBy.CURRENCY: "currency",
    SummaryGroupBy.STATUS: "status",
    SummaryGroupBy.VALUE_DATE: "value_date",
})

STATEMENT_FEED_HOSTS: frozenset[str] = frozenset({
    "feeds.pacific-clearing.example",
    "statements.metrobank-corp.example",
    "archive.asean-settlement.example",
})
WEBHOOK_TARGET_HOSTS: frozenset[str] = frozenset({
    "hooks.ledgercloud-erp.example",
    "events.treasury-hub.example",
})
ALLOWED_RECIPIENT_DOMAINS: frozenset[str] = frozenset({
    "finops.acme-holdings.example",
    "audit.acme-holdings.example",
})
ALLOWED_ARCHIVE_SUFFIXES: tuple[str, ...] = (".tar.gz", ".tgz", ".tar")
ALLOWED_MEMBER_SUFFIXES: frozenset[str] = frozenset({".csv"})
ALLOWED_OUTBOUND_HEADERS: frozenset[str] = frozenset({
    "accept", "authorization", "content-type", "idempotency-key",
    "user-agent", "x-recon-signature", "x-recon-timestamp", "x-request-id",
})

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}$")
_ACCOUNT_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{2,31}$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _require_seal(seal: object, owner: str) -> None:
    if seal is not _SEAL:
        raise PolicyError(f"{owner} must be built via its policy factory")


def clean_log_value(raw: object, max_len: int = 120) -> str:
    text = " ".join(_CTRL_RE.sub(" ", str(raw)).split())
    return text if len(text) <= max_len else text[: max_len - 3] + "..."


def mask_account_number(account_code: str) -> str:
    s = account_code.strip()
    return "****" if len(s) <= 4 else ("*" * (len(s) - 4)) + s[-4:]


def validate_account_code(raw: str) -> str:
    norm = raw.strip().upper()
    if not _ACCOUNT_RE.fullmatch(norm):
        raise PolicyError("invalid account_code format")
    return norm


def resolve_contained_path(base_root: Path, candidate: str | Path) -> Path:
    root = base_root.resolve()
    raw = str(candidate)
    if "\x00" in raw or not raw.strip():
        raise PolicyError("invalid empty or NUL path")
    cand = Path(raw)
    target = (root / cand).resolve() if not cand.is_absolute() else cand.resolve()
    if not target.is_relative_to(root):
        raise PolicyError(f"path escapes root: {clean_log_value(raw)}")
    return target


@dataclass(frozen=True, slots=True)
class LedgerQuerySpec:
    table_name: str
    sort_column: str
    sort_direction: str
    group_column: str
    status_filter: EntryStatus | None
    limit: int
    _seal: _PolicySeal

    def __post_init__(self) -> None:
        _require_seal(self._seal, "LedgerQuerySpec")
        if (
            self.table_name not in _TABLE_SQL.values()
            or self.sort_column not in _SORT_SQL.values()
            or self.sort_direction not in _ORDER_SQL.values()
            or self.group_column not in _GROUP_SQL.values()
            or (self.status_filter is not None and not isinstance(self.status_filter, EntryStatus))
            or not (1 <= self.limit <= 1000)
        ):
            raise PolicyError("query spec violates closed enum policy")

    @classmethod
    def from_names(
        cls,
        table: str,
        sort_by: str = "value_date",
        sort_order: str = "asc",
        group_by: str = "currency",
        status_filter: str | None = None,
        limit: int = 500,
    ) -> LedgerQuerySpec:
        try:
            t = LedgerTable(table.strip().lower())
            s = LedgerSortColumn(sort_by.strip().lower())
            o = SortOrder(sort_order.strip().lower())
            g = SummaryGroupBy(group_by.strip().lower())
            st = EntryStatus(status_filter.strip().lower()) if status_filter and status_filter.strip() else None
        except ValueError as exc:
            raise PolicyError(f"unsupported ledger selector: {exc}") from exc
        return cls(_TABLE_SQL[t], _SORT_SQL[s], _ORDER_SQL[o], _GROUP_SQL[g], st, int(limit), _SEAL)


MemberFilter = Callable[[tarfile.TarInfo, str], tarfile.TarInfo | None]


@dataclass(frozen=True, slots=True)
class ArchiveExtractionPolicy:
    max_archive_bytes: int
    max_member_count: int
    max_member_bytes: int
    max_total_uncompressed_bytes: int
    allowed_member_suffixes: frozenset[str]
    _seal: _PolicySeal

    def __post_init__(self) -> None:
        _require_seal(self._seal, "ArchiveExtractionPolicy")
        if min(self.max_archive_bytes, self.max_member_count, self.max_member_bytes, self.max_total_uncompressed_bytes) <= 0:
            raise PolicyError("archive limits must be positive")

    @classmethod
    def default(cls) -> ArchiveExtractionPolicy:
        return cls(25 * 1024 * 1024, 200, 16 * 1024 * 1024, 64 * 1024 * 1024, ALLOWED_MEMBER_SUFFIXES, _SEAL)

    def validate_archive_file(self, archive_path: Path) -> None:
        if not any(archive_path.name.lower().endswith(sfx) for sfx in ALLOWED_ARCHIVE_SUFFIXES):
            raise PolicyError("unsupported archive extension")
        if archive_path.is_symlink() or not archive_path.is_file():
            raise PolicyError("archive must be a regular non-symlink file")
        size = archive_path.stat().st_size
        if size <= 0 or size > self.max_archive_bytes:
            raise PolicyError(f"archive size {size} out of bounds")

    def build_member_filter(self) -> MemberFilter:
        seen, total_bytes = 0, 0
        max_members, max_single, max_total = self.max_member_count, self.max_member_bytes, self.max_total_uncompressed_bytes
        allowed = self.allowed_member_suffixes

        def _filtered(member: tarfile.TarInfo, dest_path: str) -> tarfile.TarInfo | None:
            nonlocal seen, total_bytes
            checked = tarfile.data_filter(member, dest_path)
            if checked.issym() or checked.islnk() or not (checked.isfile() or checked.isdir()):
                raise tarfile.FilterError(f"unsupported entry rejected: {checked.name}")
            seen += 1
            if seen > max_members:
                raise tarfile.FilterError(f"member count exceeds {max_members}")
            if any(p.startswith(".") and p != "." for p in Path(checked.name).parts):
                raise tarfile.FilterError(f"hidden entry rejected: {checked.name}")
            if checked.isdir():
                return checked.replace(mode=0o700)
            suffix = Path(checked.name).suffix.lower()
            if suffix not in allowed or checked.size < 0 or checked.size > max_single:
                raise tarfile.FilterError(f"disallowed member {checked.name}")
            total_bytes += checked.size
            if total_bytes > max_total:
                raise tarfile.FilterError(f"uncompressed total exceeds {max_total}")
            return checked.replace(mode=0o600)

        return _filtered


class BlockedRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self, req: urllib.request.Request, fp: object, code: int, msg: str, headers: Mapping[str, str], newurl: str
    ) -> urllib.request.Request | None:
        raise PolicyError(f"HTTP redirect ({code}) blocked")


@dataclass(frozen=True, slots=True)
class ValidatedEndpoint:
    kind: EndpointKind
    url: str
    host: str
    port: int
    path: str
    redirect: bool
    timeout_seconds: float
    max_response_bytes: int
    _seal: _PolicySeal

    def __post_init__(self) -> None:
        _require_seal(self._seal, "ValidatedEndpoint")
        if self.redirect is not False or self.port != 443:
            raise PolicyError("outbound endpoints require HTTPS:443 with redirect=False")
        allowlist = STATEMENT_FEED_HOSTS if self.kind is EndpointKind.STATEMENT_FEED else WEBHOOK_TARGET_HOSTS
        if self.host not in allowlist or not self.url.startswith(f"https://{self.host}/"):
            raise PolicyError(f"host not in allowlist: {clean_log_value(self.host)}")

    def verify_dns_targets(self) -> tuple[str, ...]:
        try:
            infos = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise PolicyError(f"DNS lookup failed for {self.host}: {exc}") from exc
        resolved: list[str] = []
        for *_prefix, sockaddr in infos:
            ip = ipaddress.ip_address(sockaddr[0])
            if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
                ip = ip.ipv4_mapped
            if not ip.is_global or ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
                raise PolicyError(f"non-public address resolved for {self.host}")
            resolved.append(str(ip))
        if not resolved:
            raise PolicyError(f"no network addresses for {self.host}")
        return tuple(dict.fromkeys(resolved))


class OutboundEndpointPolicy:
    @staticmethod
    def validate_endpoint(
        raw_url: str,
        kind: EndpointKind,
        *,
        timeout_seconds: float = 20.0,
        max_response_bytes: int = 25 * 1024 * 1024,
    ) -> ValidatedEndpoint:
        candidate = raw_url.strip()
        if not candidate or len(candidate) > 2048 or _CTRL_RE.search(candidate) or any(c.isspace() for c in candidate):
            raise PolicyError("invalid endpoint URL characters or length")
        parsed = urllib.parse.urlsplit(candidate)
        if parsed.scheme.lower() != "https" or parsed.username is not None or parsed.password is not None or "@" in parsed.netloc or parsed.hostname is None or parsed.fragment:
            raise PolicyError("only plain https URLs without userinfo or fragments are permitted")
        try:
            port = parsed.port if parsed.port is not None else 443
        except ValueError as exc:
            raise PolicyError("invalid port in endpoint URL") from exc
        host = parsed.hostname.lower()
        allowlist = STATEMENT_FEED_HOSTS if kind is EndpointKind.STATEMENT_FEED else WEBHOOK_TARGET_HOSTS
        if port != 443 or host not in allowlist:
            raise PolicyError(f"endpoint host or port not permitted: {clean_log_value(host)}")
        path = parsed.path or "/"
        if not path.startswith("/") or ".." in path.split("/"):
            raise PolicyError("invalid endpoint path")
        canonical = f"https://{host}{path}" + (f"?{parsed.query}" if parsed.query else "")
        return ValidatedEndpoint(
            kind, canonical, host, 443, path, False,
            min(max(float(timeout_seconds), 2.0), 60.0),
            min(max(int(max_response_bytes), 4096), 30 * 1024 * 1024),
            _SEAL,
        )

    @staticmethod
    def validate_headers(headers: Mapping[str, str]) -> dict[str, str]:
        cleaned: dict[str, str] = {}
        for key, value in headers.items():
            k = key.strip()
            if k.lower() not in ALLOWED_OUTBOUND_HEADERS or _CTRL_RE.search(k) or _CTRL_RE.search(value):
                raise PolicyError(f"disallowed outbound header: {clean_log_value(k)}")
            cleaned[k] = value.strip()
        return cleaned

    @staticmethod
    def build_https_opener() -> urllib.request.OpenerDirector:
        tls_ctx = ssl.create_default_context()
        tls_ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        tls_ctx.check_hostname = True
        tls_ctx.verify_mode = ssl.CERT_REQUIRED
        opener = urllib.request.OpenerDirector()
        opener.add_handler(urllib.request.HTTPSHandler(context=tls_ctx))
        opener.add_handler(urllib.request.HTTPDefaultErrorHandler())
        opener.add_handler(urllib.request.HTTPErrorProcessor())
        opener.add_handler(BlockedRedirectHandler())
        return opener


def _escape_cell(value: object, max_len: int = 240) -> str:
    text = str(value).replace("\x00", "").strip()
    return html.escape(text if len(text) <= max_len else text[: max_len - 3] + "...", quote=True)


def _validate_mail_address(raw: str) -> str:
    addr = raw.strip()
    if _CTRL_RE.search(addr) or not _EMAIL_RE.fullmatch(addr) or addr.rsplit("@", 1)[1].lower() not in ALLOWED_RECIPIENT_DOMAINS:
        raise PolicyError(f"email address not permitted: {clean_log_value(addr)}")
    return addr


@dataclass(frozen=True, slots=True)
class MailDiscrepancyRow:
    reference_no: str
    value_date: str
    counterparty: str
    narrative: str
    amount_display: str
    reason: str
    _seal: _PolicySeal

    def __post_init__(self) -> None:
        _require_seal(self._seal, "MailDiscrepancyRow")


@dataclass(frozen=True, slots=True)
class MailSummaryView:
    sender: str
    recipients: tuple[str, ...]
    subject: str
    batch_id: str
    account_label: str
    period_label: str
    generated_at: str
    operator_note: str
    matched_count: str
    discrepancy_count: str
    duplicate_count: str
    discrepancy_rows: tuple[MailDiscrepancyRow, ...]
    plain_lines: tuple[str, ...]
    _seal: _PolicySeal

    def __post_init__(self) -> None:
        _require_seal(self._seal, "MailSummaryView")
        if not self.recipients:
            raise PolicyError("at least one recipient is required")


@dataclass(frozen=True, slots=True)
class MailContentPolicy:
    sender: str
    recipients: tuple[str, ...]
    max_discrepancy_rows: int
    _seal: _PolicySeal

    def __post_init__(self) -> None:
        _require_seal(self._seal, "MailContentPolicy")

    @classmethod
    def from_addresses(cls, sender: str, recipients: Iterable[str], max_discrepancy_rows: int = 150) -> MailContentPolicy:
        valid_sender = _validate_mail_address(sender)
        valid_recips = tuple(dict.fromkeys(_validate_mail_address(r) for r in recipients))
        if not valid_recips or len(valid_recips) > 25:
            raise PolicyError("recipient list must contain 1-25 addresses")
        return cls(valid_sender, valid_recips, min(max(int(max_discrepancy_rows), 1), 500), _SEAL)

    def build_summary_view(
        self,
        *,
        batch_id: str,
        account_code: str,
        start_date: date,
        end_date: date,
        generated_at: datetime,
        operator_note: str,
        matched_count: int,
        discrepancy_count: int,
        duplicate_count: int,
        discrepancies: Iterable[Mapping[str, object]],
    ) -> MailSummaryView:
        masked = mask_account_number(account_code)
        period = f"{start_date.isoformat()} to {end_date.isoformat()}"
        subject = _CTRL_RE.sub(" ", f"[Recon] {masked} ({period}) - {discrepancy_count} discrepancies").strip()[:180]
        plain = [
            f"Batch {clean_log_value(batch_id, 64)} | Account {masked} | Period {period}",
            f"Matched: {matched_count} | Discrepancies: {discrepancy_count} | Duplicates: {duplicate_count}",
        ]
        if operator_note.strip():
            plain.append(f"Note: {clean_log_value(operator_note, 200)}")

        disc_rows: list[MailDiscrepancyRow] = []
        for idx, row in enumerate(discrepancies):
            if idx >= self.max_discrepancy_rows:
                break
            disc_rows.append(MailDiscrepancyRow(
                _escape_cell(row["reference_no"], 64),
                _escape_cell(row["value_date"], 24),
                _escape_cell(row["counterparty"], 120),
                _escape_cell(row["narrative"], 220),
                _escape_cell(row["amount_display"], 32),
                _escape_cell(row["reason"], 96),
                _SEAL,
            ))
            plain.append(
                f"- [{clean_log_value(row['reason'], 40)}] "
                f"{clean_log_value(row['reference_no'], 48)} {clean_log_value(row['amount_display'], 24)}"
            )

        return MailSummaryView(
            self.sender,
            self.recipients,
            subject,
            _escape_cell(batch_id, 64),
            _escape_cell(masked, 32),
            _escape_cell(period, 48),
            _escape_cell(generated_at.isoformat(timespec="seconds"), 40),
            _escape_cell(operator_note or "Scheduled daily run", 240),
            _escape_cell(matched_count, 24),
            _escape_cell(discrepancy_count, 24),
            _escape_cell(duplicate_count, 24),
            tuple(disc_rows),
            tuple(plain),
            _SEAL,
        )


def load_env_secret(var_name: str, *, required: bool = True) -> str:
    value = os.environ.get(var_name, "").strip()
    if required and not value:
        raise PolicyError(f"required environment variable {var_name} is not set")
    return value
