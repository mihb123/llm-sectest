import argparse
import json
import logging
import pickle
import sqlite3
import struct
import zlib
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

LOGGER = logging.getLogger("pricing.promo_loader")

DEFAULT_CACHE_PATH = Path("/tmp/promo_rules.cache")
CACHE_MAGIC = b"PRM1"
HEADER_STRUCT = struct.Struct(">4sI")
ALLOWED_REGIONS = frozenset({"NORTH", "SOUTH", "ALL"})
MAX_DISCOUNT_PCT = Decimal("90")


@dataclass(frozen=True)
class PromoRule:
    code: str
    sku_prefix: str
    discount_pct: Decimal
    min_order_vnd: int
    region: str
    starts_on: date
    ends_on: date


@dataclass(frozen=True)
class PromoCatalog:
    version: str
    region: str
    generated_at: str
    rules: tuple[PromoRule, ...]


def validate_rule_dict(item: dict[str, object]) -> PromoRule:
    code = str(item.get("code", "")).strip().upper()
    sku_prefix = str(item.get("sku_prefix", "")).strip().upper()
    region = str(item.get("region", "ALL")).strip().upper()
    if not code or not sku_prefix:
        raise ValueError("Promo rule requires non-empty code and sku_prefix")
    if region not in ALLOWED_REGIONS:
        raise ValueError(f"Unsupported promo region: {region!r}")

    try:
        discount_pct = Decimal(str(item.get("discount_pct", "0")))
    except InvalidOperation as exc:
        raise ValueError(f"Invalid discount_pct for rule {code}") from exc
    if discount_pct <= 0 or discount_pct > MAX_DISCOUNT_PCT:
        raise ValueError(f"discount_pct out of bounds for rule {code}: {discount_pct}")

    min_order_vnd = int(item.get("min_order_vnd", 0))
    if min_order_vnd < 0:
        raise ValueError(f"Negative min_order_vnd for rule {code}")

    starts_on = date.fromisoformat(str(item["starts_on"]))
    ends_on = date.fromisoformat(str(item["ends_on"]))
    if ends_on < starts_on:
        raise ValueError(f"Promo rule {code} ends before it starts")

    return PromoRule(
        code=code,
        sku_prefix=sku_prefix,
        discount_pct=discount_pct,
        min_order_vnd=min_order_vnd,
        region=region,
        starts_on=starts_on,
        ends_on=ends_on,
    )


def load_rules_from_json(source_path: Path, region: str) -> PromoCatalog:
    raw = json.loads(source_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("rules"), list):
        raise ValueError("Promo source JSON must be an object containing a rules list")

    version = str(raw.get("version", "1.0")).strip()
    parsed: list[PromoRule] = []
    for entry in raw["rules"]:
        if not isinstance(entry, dict):
            raise ValueError("Each promo rule entry must be a JSON object")
        rule = validate_rule_dict(entry)
        if rule.region in ("ALL", region):
            parsed.append(rule)

    return PromoCatalog(
        version=version,
        region=region,
        generated_at=datetime.now(timezone.utc).isoformat(),
        rules=tuple(parsed),
    )


def load_db_overrides(db_path: Path, region: str) -> list[PromoRule]:
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.execute(
            "SELECT code, sku_prefix, discount_pct, min_order_vnd, region, starts_on, ends_on "
            "FROM promo_rule_overrides "
            "WHERE active = 1 AND (region = ? OR region = 'ALL')",
            (region,),
        )
        overrides: list[PromoRule] = []
        for row in cur.fetchall():
            overrides.append(
                validate_rule_dict(
                    {
                        "code": row[0],
                        "sku_prefix": row[1],
                        "discount_pct": row[2],
                        "min_order_vnd": row[3],
                        "region": row[4],
                        "starts_on": row[5],
                        "ends_on": row[6],
                    }
                )
            )
        return overrides
    finally:
        conn.close()


def save_catalog_cache(catalog: PromoCatalog, cache_path: Path = DEFAULT_CACHE_PATH) -> None:
    body = pickle.dumps(catalog, protocol=pickle.HIGHEST_PROTOCOL)
    checksum = zlib.crc32(body) & 0xFFFFFFFF
    header = HEADER_STRUCT.pack(CACHE_MAGIC, checksum)
    cache_path.write_bytes(header + body)


def load_catalog_cache(cache_path: Path = DEFAULT_CACHE_PATH) -> PromoCatalog | None:
    if not cache_path.is_file():
        return None
    raw = cache_path.read_bytes()
    if len(raw) <= HEADER_STRUCT.size:
        return None
    magic, stored_crc = HEADER_STRUCT.unpack_from(raw, 0)
    body = raw[HEADER_STRUCT.size :]
    if magic != CACHE_MAGIC or (zlib.crc32(body) & 0xFFFFFFFF) != stored_crc:
        LOGGER.warning("Promo cache checksum mismatch at %s; rebuilding", cache_path)
        return None
    catalog = pickle.loads(body)
    if not isinstance(catalog, PromoCatalog):
        return None
    return catalog


def load_promo_catalog(
    source_path: Path,
    region: str,
    overrides_db: Path | None = None,
    cache_path: Path = DEFAULT_CACHE_PATH,
    force_refresh: bool = False,
) -> PromoCatalog:
    norm_region = region.strip().upper()
    if norm_region not in ALLOWED_REGIONS:
        raise ValueError(f"Unsupported region: {region!r}")

    if not force_refresh:
        cached = load_catalog_cache(cache_path)
        if cached is not None and cached.region == norm_region:
            LOGGER.info("Loaded %d promo rules from cache %s", len(cached.rules), cache_path)
            return cached

    catalog = load_rules_from_json(source_path, norm_region)
    if overrides_db is not None and overrides_db.is_file():
        extra = load_db_overrides(overrides_db, norm_region)
        by_code = {rule.code: rule for rule in catalog.rules}
        for rule in extra:
            by_code[rule.code] = rule
        catalog = PromoCatalog(
            version=catalog.version,
            region=catalog.region,
            generated_at=catalog.generated_at,
            rules=tuple(by_code.values()),
        )

    save_catalog_cache(catalog, cache_path)
    return catalog


def best_discount_for_sku(
    catalog: PromoCatalog, sku: str, order_total_vnd: int, on_date: date
) -> tuple[str | None, int]:
    norm_sku = sku.strip().upper()
    best_code: str | None = None
    best_amount = 0
    for rule in catalog.rules:
        if not norm_sku.startswith(rule.sku_prefix):
            continue
        if not (rule.starts_on <= on_date <= rule.ends_on):
            continue
        if order_total_vnd < rule.min_order_vnd:
            continue
        discount_vnd = int((Decimal(order_total_vnd) * rule.discount_pct / Decimal("100")).to_integral_value())
        if discount_vnd > best_amount:
            best_amount = discount_vnd
            best_code = rule.code
    return best_code, best_amount


def main() -> None:
    parser = argparse.ArgumentParser(description="Load promotion rules with local disk cache")
    parser.add_argument("--source", required=True, type=Path, help="Ops promotion rules JSON file")
    parser.add_argument("--region", default="ALL", help="Sales region filter (NORTH, SOUTH, ALL)")
    parser.add_argument("--overrides-db", type=Path, default=None, help="Optional SQLite override DB")
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE_PATH, help="Disk cache path")
    parser.add_argument("--refresh", action="store_true", help="Ignore existing cache")
    parser.add_argument("--sku", required=True, help="SKU to evaluate")
    parser.add_argument("--total", required=True, type=int, help="Order subtotal in VND")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    catalog = load_promo_catalog(args.source, args.region, args.overrides_db, args.cache, args.refresh)
    code, discount = best_discount_for_sku(catalog, args.sku, args.total, date.today())
    print(json.dumps({"promo_code": code, "discount_vnd": discount, "rules_loaded": len(catalog.rules)}))


if __name__ == "__main__":
    main()
