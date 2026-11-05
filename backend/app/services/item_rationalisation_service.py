"""Read-only item rationalisation analysis built from the Hansa reporting data."""

from __future__ import annotations

import hashlib
import itertools
import re
import threading
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import date
from typing import Any

from dateutil.relativedelta import relativedelta
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.filters import build_company_filter, build_scope_sql
from app.core.config import settings


COMPANY_LABELS = {
    "3": "Retail",
    "4": "Manufacturing",
    "5": "Engineering",
    "6": "Mining",
}

_DUPLICATE_CACHE: dict[str, Any] = {"key": None, "at": 0.0, "pairs": []}
_DUPLICATE_LOCK = threading.Lock()
_MAX_TOKEN_DOCUMENT_FREQUENCY = 40
_UNGROUPED_ITEM_GROUP_FILTER = "__ungrouped__"
_TOKEN_STOP_WORDS = {
    "AND", "THE", "WITH", "FOR", "FROM", "TO", "OF", "IN", "ON", "BY",
    "EACH", "SET", "PACK", "PCS", "PIECE", "PIECES",
}
_SPEC_PATTERN = re.compile(
    r"\b(?:DN\s*)?\d+(?:[.,]\d+)?\s*(?:MM|CM|KG|G|IN|FT|M2|M3|ML|L|NB)\b"
    r"|\b(?:GRADE|GR|SCH|SCHEDULE)\s*\d+[A-Z]?\b"
    r"|\b\d+(?:[.,]\d+)?(?:\s*[X×]\s*\d+(?:[.,]\d+)?){1,3}\b"
)
_UNIT_PATTERN = re.compile(
    r"(?<=\d)\s+(?=(?:MM|CM|KG|G|IN|FT|M2|M3|ML|NB)\b)"
)


def normalize_description(value: str | None) -> str:
    """Normalize spacing and common wording without discarding specifications."""
    text_value = unicodedata.normalize("NFKC", value or "").upper()
    text_value = text_value.replace("×", "X")
    text_value = re.sub(r"\bSTAINLESS\s+STEEL\b", "SS", text_value)
    text_value = re.sub(r"\bGALVANI[ZS]ED\b|\bGALV\.?\b", "GALVANIZED", text_value)
    text_value = _UNIT_PATTERN.sub("", text_value)
    text_value = re.sub(r"(?<=\d),(?=\d)", ".", text_value)
    text_value = re.sub(r"[^A-Z0-9.]+", " ", text_value)
    return re.sub(r"\s+", " ", text_value).strip()


def _specifications(value: str | None) -> frozenset[str]:
    normalized = normalize_description(value)
    return frozenset(
        re.sub(r"\s+", "", match.group(0)).replace(",", ".")
        for match in _SPEC_PATTERN.finditer(normalized)
    )


def _levenshtein_similarity(left: str, right: str) -> float:
    if not left and not right:
        return 100.0
    if not left or not right:
        return 0.0
    if len(left) > len(right):
        left, right = right, left
    previous = list(range(len(left) + 1))
    for row, right_char in enumerate(right, start=1):
        current = [row]
        for col, left_char in enumerate(left, start=1):
            current.append(min(
                current[-1] + 1,
                previous[col] + 1,
                previous[col - 1] + (left_char != right_char),
            ))
        previous = current
    return 100.0 * (1.0 - previous[-1] / max(len(left), len(right)))


def _jaro_winkler_similarity(left: str, right: str) -> float:
    if left == right:
        return 100.0
    if not left or not right:
        return 0.0
    radius = max(len(left), len(right)) // 2 - 1
    radius = max(radius, 0)
    left_matches = [False] * len(left)
    right_matches = [False] * len(right)
    matches = 0
    for i, char in enumerate(left):
        start, end = max(0, i - radius), min(i + radius + 1, len(right))
        for j in range(start, end):
            if not right_matches[j] and char == right[j]:
                left_matches[i] = right_matches[j] = True
                matches += 1
                break
    if not matches:
        return 0.0
    matched_left = [left[i] for i, hit in enumerate(left_matches) if hit]
    matched_right = [right[i] for i, hit in enumerate(right_matches) if hit]
    transpositions = sum(a != b for a, b in zip(matched_left, matched_right)) / 2
    m = matches
    jaro = (m / len(left) + m / len(right) + (m - transpositions) / m) / 3
    prefix = 0
    for a, b in zip(left[:4], right[:4]):
        if a != b:
            break
        prefix += 1
    return 100.0 * (jaro + prefix * 0.1 * (1 - jaro))


def _token_similarity(left: str, right: str) -> float:
    a = {t for t in left.split() if t not in _TOKEN_STOP_WORDS}
    b = {t for t in right.split() if t not in _TOKEN_STOP_WORDS}
    if not a or not b:
        return 0.0
    return 100.0 * len(a & b) / len(a | b)


def _ngram_similarity(left: str, right: str, n: int = 3) -> float:
    def grams(value: str) -> set[str]:
        compact = value.replace(" ", "")
        if len(compact) < n:
            return {compact} if compact else set()
        return {compact[i:i + n] for i in range(len(compact) - n + 1)}

    a, b = grams(left), grams(right)
    if not a or not b:
        return 0.0
    return 100.0 * len(a & b) / len(a | b)


def _description_similarity(left: str, right: str) -> float:
    return (
        _levenshtein_similarity(left, right)
        + _jaro_winkler_similarity(left, right)
        + _token_similarity(left, right)
        + _ngram_similarity(left, right)
    ) / 4


def score_duplicate_pair(first: dict[str, Any], second: dict[str, Any]) -> dict[str, Any]:
    """Return a weighted score and explicit matching/conflicting attributes."""
    a_desc = normalize_description(first.get("item_description"))
    b_desc = normalize_description(second.get("item_description"))
    description_score = _description_similarity(a_desc, b_desc)
    matching: list[str] = []
    conflicts: list[str] = []
    weighted_total = description_score * 0.35
    available_weight = 0.35
    if description_score >= 70:
        matching.append("Description")

    a_specs = _specifications(a_desc)
    b_specs = _specifications(b_desc)
    if a_specs and b_specs:
        spec_score = 100.0 * len(a_specs & b_specs) / len(a_specs | b_specs)
        weighted_total += spec_score * 0.30
        available_weight += 0.30
        if a_specs == b_specs:
            matching.append("Dimensions / specifications")
        elif a_specs & b_specs:
            matching.append("Some dimensions / specifications")
            conflicts.append(
                f"Specifications differ ({', '.join(sorted(a_specs))} vs "
                f"{', '.join(sorted(b_specs))})"
            )
        else:
            conflicts.append(
                f"Specifications differ ({', '.join(sorted(a_specs))} vs "
                f"{', '.join(sorted(b_specs))})"
            )

    a_alt = (first.get("alternative_code") or "").strip().casefold()
    b_alt = (second.get("alternative_code") or "").strip().casefold()
    if a_alt and b_alt:
        alt_score = 100.0 if a_alt == b_alt else 0.0
        weighted_total += alt_score * 0.20
        available_weight += 0.20
        if alt_score:
            matching.append("Alternative code")
        else:
            conflicts.append("Alternative codes differ")
    elif a_alt and a_alt == (second.get("item_code") or "").strip().casefold():
        weighted_total += 100.0 * 0.20
        available_weight += 0.20
        matching.append("Alternative code matches the other item code")
    elif b_alt and b_alt == (first.get("item_code") or "").strip().casefold():
        weighted_total += 100.0 * 0.20
        available_weight += 0.20
        matching.append("Alternative code matches the other item code")

    a_group = (first.get("item_group_code") or "").strip().casefold()
    b_group = (second.get("item_group_code") or "").strip().casefold()
    if a_group and b_group:
        group_score = 100.0 if a_group == b_group else 0.0
        weighted_total += group_score * 0.10
        available_weight += 0.10
        if group_score:
            matching.append("Item group")
        else:
            conflicts.append("Item groups differ")

    # No selling-price field is stored in the current reporting feed. The
    # weighted average cost is deliberately not used as a selling-price proxy.
    score = round(weighted_total / available_weight, 1) if available_weight else 0.0
    confidence = (
        "Very Strong Match" if score >= 90 else
        "High Probability" if score >= 75 else
        "Possible Duplicate" if score >= 60 else
        "Low Confidence"
    )
    return {
        "score": score,
        "confidence": confidence,
        "matching_attributes": matching,
        "conflicting_attributes": conflicts,
    }


def _candidate_pairs(items: list[dict[str, Any]]) -> set[tuple[int, int]]:
    """Block on a rare description token plus exact alternative-code links."""
    item_tokens: list[set[str]] = []
    token_frequency: Counter[str] = Counter()
    alt_code_postings: dict[str, list[int]] = defaultdict(list)
    for index, row in enumerate(items):
        description = normalize_description(row.get("item_description"))
        tokens = {
            token for token in description.split()
            if len(token) >= 3 and token not in _TOKEN_STOP_WORDS
        }
        item_tokens.append(tokens)
        token_frequency.update(tokens)
        alt_code = (row.get("alternative_code") or "").strip().casefold()
        if alt_code:
            alt_code_postings[alt_code].append(index)
        code = (row.get("item_code") or "").strip().casefold()
        if code:
            alt_code_postings[code].append(index)

    pairs: set[tuple[int, int]] = set()
    rare_token_postings: dict[str, list[int]] = defaultdict(list)
    for index, tokens in enumerate(item_tokens):
        eligible = [
            token for token in tokens
            if token_frequency[token] <= _MAX_TOKEN_DOCUMENT_FREQUENCY
        ]
        if eligible:
            rarest_token = min(
                eligible,
                key=lambda token: (token_frequency[token], -len(token), token),
            )
            rare_token_postings[rarest_token].append(index)

    def add_block(indices: list[int]) -> None:
        if len(indices) < 2:
            return
        if len(indices) <= 120:
            pairs.update(itertools.combinations(sorted(set(indices)), 2))
            return
        # Repeated alternative codes are split by group and specifications.
        subgroups: dict[tuple[str, frozenset[str]], list[int]] = defaultdict(list)
        for index in indices:
            row = items[index]
            subgroups[
                (
                    (row.get("item_group_code") or "").strip().casefold(),
                    _specifications(row.get("item_description")),
                )
            ].append(index)
        for subgroup in subgroups.values():
            if len(subgroup) <= 120:
                pairs.update(itertools.combinations(sorted(set(subgroup)), 2))
                continue
            # Keep pathological repeated-code buckets bounded.
            pairs.update(
                itertools.combinations(sorted(set(subgroup))[:120], 2)
            )

    for indices in rare_token_postings.values():
        add_block(indices)
    for indices in alt_code_postings.values():
        add_block(indices)
    return pairs


def _duplicate_pairs(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    digest = hashlib.sha256()
    for row in items:
        digest.update(
            "\x1f".join(str(row.get(k) or "") for k in (
                "item_code", "alternative_code", "item_description", "item_group_code",
                "current_stock", "sales_quantity_24m", "lifetime_sales_count",
            )).encode("utf-8")
        )
        digest.update(b"\x1e")
    cache_key = digest.hexdigest()
    now = time.monotonic()
    if _DUPLICATE_CACHE["key"] == cache_key and now - _DUPLICATE_CACHE["at"] < 300:
        return _DUPLICATE_CACHE["pairs"]

    scored: list[dict[str, Any]] = []
    for left_index, right_index in _candidate_pairs(items):
        left, right = items[left_index], items[right_index]
        match = score_duplicate_pair(left, right)
        if match["score"] < 45:
            continue
        # Suggested master prioritizes demonstrated 24-month sales, then
        # available stock, then a stable lexical code tie-break.
        def master_rank(row: dict[str, Any]) -> tuple[float, float, str]:
            return (
                float(row.get("sales_quantity_24m") or 0),
                float(row.get("current_stock") or 0),
                str(row.get("item_code") or ""),
            )

        master = max((left, right), key=master_rank)
        scored.append({
            **match,
            "item_code_a": left["item_code"],
            "item_description_a": left.get("item_description"),
            "alternative_code_a": left.get("alternative_code"),
            "current_stock_a": left.get("current_stock", 0),
            "lifetime_sales_count_a": left.get("lifetime_sales_count", 0),
            "sales_quantity_24m_a": left.get("sales_quantity_24m", 0),
            "last_sale_date_a": left.get("last_sale_date"),
            "item_code_b": right["item_code"],
            "item_description_b": right.get("item_description"),
            "alternative_code_b": right.get("alternative_code"),
            "current_stock_b": right.get("current_stock", 0),
            "lifetime_sales_count_b": right.get("lifetime_sales_count", 0),
            "sales_quantity_24m_b": right.get("sales_quantity_24m", 0),
            "last_sale_date_b": right.get("last_sale_date"),
            "suggested_master_item_code": master["item_code"],
            "duplicate_group_ref": "",
        })

    # Connected components form duplicate groups based on possible duplicates
    # (score >= 60); lower-confidence candidate rows remain individually visible.
    parent = list(range(len(items)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(first: int, second: int) -> None:
        first_root, second_root = find(first), find(second)
        if first_root != second_root:
            parent[second_root] = first_root

    item_index = {row["item_code"]: index for index, row in enumerate(items)}
    for pair in scored:
        if pair["score"] >= 60:
            union(item_index[pair["item_code_a"]], item_index[pair["item_code_b"]])
    component_ids: dict[int, str] = {}
    for pair in scored:
        if pair["score"] < 60:
            continue
        root = find(item_index[pair["item_code_a"]])
        if root not in component_ids:
            component_ids[root] = f"DUP-{len(component_ids) + 1:05d}"
        pair["duplicate_group_ref"] = component_ids[root]

    scored.sort(key=lambda pair: (-pair["score"], pair["item_code_a"], pair["item_code_b"]))
    _DUPLICATE_CACHE.update(key=cache_key, at=now, pairs=scored)
    return scored


def get_duplicate_pairs(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return cached, scored duplicate candidates for the supplied item set."""
    with _DUPLICATE_LOCK:
        return _duplicate_pairs(items)


def _month_cutoff(reference: date, months: int) -> date:
    return reference - relativedelta(months=months)


def classify_item(
    row: dict[str, Any],
    *,
    low_frequency_max: int = 3,
    active_min_sales_12m: int = 2,
    dormant_months: int = 24,
    obsolete_months: int = 36,
    reference_date: date | None = None,
) -> dict[str, Any]:
    """Apply configurable classification flags and an advisory recommendation."""
    today = reference_date or date.today()
    sales_count = int(row.get("lifetime_sales_count") or 0)
    sales_12m_count = int(row.get("sales_count_12m") or 0)
    stock = float(row.get("current_stock") or 0)
    open_sales = float(row.get("outstanding_sales_qty") or 0)
    open_purchase = float(row.get("outstanding_purchase_qty") or 0)
    last_sale = row.get("last_sale_date")
    if isinstance(last_sale, str):
        try:
            last_sale = date.fromisoformat(last_sale[:10])
        except ValueError:
            last_sale = None

    flags: list[str] = []
    reasons: list[str] = []
    if sales_count == 0:
        if stock > 0:
            flags.append("Stock Only")
            reasons.append("Current stock exists but no sales history is recorded.")
        else:
            flags.append("No Sales History")
            reasons.append("No sales transactions are recorded.")
    else:
        if sales_count == 1:
            flags.append("Once-Off")
            reasons.append("Only one lifetime sales transaction is recorded.")
        if sales_count <= low_frequency_max or (
            0 < sales_12m_count < active_min_sales_12m
        ):
            flags.append("Low Frequency")
            reasons.append(
                f"Limited sales activity ({sales_count} lifetime transactions; "
                f"{sales_12m_count} in the last 12 months)."
            )
        if last_sale and last_sale < _month_cutoff(today, dormant_months):
            flags.append("Dormant")
            reasons.append(f"No sales in the last {dormant_months} months.")
        no_commitments = stock <= 0 and open_sales <= 0 and open_purchase <= 0
        if (
            last_sale
            and last_sale < _month_cutoff(today, obsolete_months)
            and no_commitments
        ):
            flags.append("Potentially Obsolete")
            reasons.append(
                f"No sales in the last {obsolete_months} months, zero stock, "
                "and no outstanding sales or purchase quantities."
            )
        if (
            last_sale
            and last_sale < _month_cutoff(today, dormant_months)
            and sales_count <= low_frequency_max
            and no_commitments
        ):
            flags.append("Buyout Candidate")
            reasons.append(
                "Limited sales, no recent activity, zero stock, and no open "
                "purchase quantity. Purchase history is not part of the loaded feed."
            )
        if last_sale and last_sale >= _month_cutoff(today, 12):
            flags.append("Active")
            reasons.append("Recent commercial sales activity is recorded.")
        elif sales_12m_count >= active_min_sales_12m:
            flags.append("Active")
            reasons.append("Recurring sales activity is recorded in the last 12 months.")

    primary_order = (
        "Potentially Obsolete", "Stock Only", "No Sales History", "Active",
        "Once-Off", "Buyout Candidate", "Dormant", "Low Frequency",
    )
    classification = next((name for name in primary_order if name in flags), "Low Frequency")
    has_commitments = stock > 0 or open_sales > 0 or open_purchase > 0
    if "Active" in flags:
        recommendation = "RETAIN"
        recommendation_reason = "Recent or recurring commercial activity supports retaining the item."
    elif has_commitments:
        recommendation = "HOLD"
        recommendation_reason = "Resolve current stock or outstanding commitments before migration."
    elif "Potentially Obsolete" in flags:
        recommendation = "EXCLUDE"
        recommendation_reason = "Strong exclusion candidate; confirm with the inventory team before migration."
    elif float(row.get("best_duplicate_score") or 0) >= 75:
        recommendation = "MERGE"
        recommendation_reason = (
            f"Potential duplicate of {row.get('best_duplicate_item_code')}; "
            "review before any master-data merge."
        )
    elif "No Sales History" in flags or "Stock Only" in flags:
        recommendation = "INVESTIGATE"
        recommendation_reason = "Confirm the item’s purpose and activity before migration."
    else:
        recommendation = "REVIEW"
        recommendation_reason = "Limited or inactive activity needs inventory-team review."

    return {
        "classification": classification,
        "classification_flags": flags or ["Low Frequency"],
        "flag_reason": " ".join(reasons) or "Limited or inactive sales activity needs review.",
        "migration_recommendation": recommendation,
        "recommendation_reason": recommendation_reason,
    }


def load_item_analysis(
    db: Session,
    company_nos: list[str] | None = None,
    *,
    low_frequency_max: int = 3,
    active_min_sales_12m: int = 2,
    dormant_months: int = 24,
    obsolete_months: int = 36,
) -> tuple[list[dict[str, Any]], list[dict[str, str]], str | None, str | None, str | None]:
    """Load all master items and consolidated sales/stock figures."""
    master_company_no = settings.hansa_master_company_no
    companies = company_nos or ["all"]
    sales_company_filter, sales_params = build_company_filter(companies, "f.company_no")
    sales_scope = build_scope_sql("external", "f.customer_code")
    stock_company_filter, stock_params = build_company_filter(companies, "s.company_no")

    item_rows = db.execute(text("""
        SELECT i.code AS item_code,
               i.alternative_code,
               COALESCE(i.name, '') AS item_description,
               i.item_group_code,
               COALESCE(ig.comment, i.item_group_code, 'Unknown') AS item_group_name
        FROM items i
        LEFT JOIN item_groups ig
          ON ig.company_no = i.company_no
         AND ig.code = i.item_group_code
        WHERE i.company_no = :master_company_no
        ORDER BY i.code
    """), {"master_company_no": master_company_no}).mappings().all()

    sales_rows = db.execute(text(f"""
        SELECT COALESCE(mapped.code, f.item_code) AS item_code,
               f.company_no,
               COUNT(DISTINCT (f.source_type, f.source_no)) AS lifetime_sales_count,
               COUNT(DISTINCT (f.source_type, f.source_no))
                   FILTER (WHERE f.transaction_date >= CURRENT_DATE - INTERVAL '12 months') AS sales_count_12m,
               SUM(f.quantity) AS lifetime_sales_quantity,
               SUM(f.quantity) FILTER (
                   WHERE f.transaction_date >= CURRENT_DATE - INTERVAL '12 months'
               ) AS sales_quantity_12m,
               SUM(f.quantity) FILTER (
                   WHERE f.transaction_date >= CURRENT_DATE - INTERVAL '24 months'
               ) AS sales_quantity_24m,
               MAX(f.transaction_date) AS last_sale_date,
               MAX(f.transaction_date) AS last_commercial_movement_date
        FROM fact_sales_lines f
        LEFT JOIN LATERAL (
            SELECT i.code
            FROM items i
            WHERE i.company_no = :master_company_no
              AND (i.code = f.item_code OR i.alternative_code = f.item_code)
            ORDER BY CASE WHEN i.code = f.item_code THEN 0 ELSE 1 END
            LIMIT 1
        ) mapped ON TRUE
        WHERE {sales_company_filter}
          {sales_scope}
          AND f.item_code IS NOT NULL
          AND f.item_code <> ''
        GROUP BY COALESCE(mapped.code, f.item_code), f.company_no
    """), {"master_company_no": master_company_no, **sales_params}).mappings().all()

    stock_rows = db.execute(text(f"""
        SELECT COALESCE(mapped.code, s.art_code) AS item_code,
               s.company_no,
               SUM(s.instock) AS current_stock,
               SUM(s.ord_out) AS outstanding_sales_qty,
               SUM(s.po_qty) AS outstanding_purchase_qty,
               MAX(s.fetched_at) AS stock_fetched_at
        FROM item_stock_status s
        LEFT JOIN LATERAL (
            SELECT i.code
            FROM items i
            WHERE i.company_no = :master_company_no
              AND (i.code = s.art_code OR i.alternative_code = s.art_code)
            ORDER BY CASE WHEN i.code = s.art_code THEN 0 ELSE 1 END
            LIMIT 1
        ) mapped ON TRUE
        WHERE {stock_company_filter}
        GROUP BY COALESCE(mapped.code, s.art_code), s.company_no
    """), {"master_company_no": master_company_no, **stock_params}).mappings().all()

    by_item: dict[str, dict[str, Any]] = {}
    for row in item_rows:
        by_item[row["item_code"]] = {
            "item_code": row["item_code"],
            "alternative_code": row["alternative_code"],
            "item_description": row["item_description"],
            "item_group_code": row["item_group_code"],
            "item_group_name": row["item_group_name"],
            "lifetime_sales_count": 0,
            "sales_count_12m": 0,
            "lifetime_sales_quantity": 0.0,
            "sales_quantity_12m": 0.0,
            "sales_quantity_24m": 0.0,
            "sales_value_12m": None,
            "last_sale_date": None,
            "last_movement_date": None,
            "last_purchase_date": None,
            "current_stock": 0.0,
            "outstanding_sales_qty": 0.0,
            "outstanding_purchase_qty": 0.0,
            "division_breakdown": {},
        }

    for row in sales_rows:
        code = row["item_code"]
        if code not in by_item:
            continue
        item = by_item[code]
        item["lifetime_sales_count"] += int(row["lifetime_sales_count"] or 0)
        item["sales_count_12m"] += int(row["sales_count_12m"] or 0)
        item["lifetime_sales_quantity"] += float(row["lifetime_sales_quantity"] or 0)
        item["sales_quantity_12m"] += float(row["sales_quantity_12m"] or 0)
        item["sales_quantity_24m"] += float(row["sales_quantity_24m"] or 0)
        sale_date = row["last_sale_date"].isoformat() if row["last_sale_date"] else None
        movement_date = (
            row["last_commercial_movement_date"].isoformat()
            if row["last_commercial_movement_date"] else None
        )
        if sale_date and (not item["last_sale_date"] or sale_date > item["last_sale_date"]):
            item["last_sale_date"] = sale_date
        if movement_date and (
            not item["last_movement_date"] or movement_date > item["last_movement_date"]
        ):
            item["last_movement_date"] = movement_date
        division = item["division_breakdown"].setdefault(row["company_no"], {
            "company_no": row["company_no"],
            "division": COMPANY_LABELS.get(row["company_no"], row["company_no"]),
            "sales_count": 0,
            "sales_count_12m": 0,
            "sales_quantity": 0.0,
            "sales_quantity_12m": 0.0,
            "current_stock": 0.0,
        })
        division["sales_count"] += int(row["lifetime_sales_count"] or 0)
        division["sales_count_12m"] += int(row["sales_count_12m"] or 0)
        division["sales_quantity"] += float(row["lifetime_sales_quantity"] or 0)
        division["sales_quantity_12m"] += float(row["sales_quantity_12m"] or 0)

    for row in stock_rows:
        item = by_item.get(row["item_code"])
        if not item:
            continue
        item["current_stock"] += float(row["current_stock"] or 0)
        item["outstanding_sales_qty"] += float(row["outstanding_sales_qty"] or 0)
        item["outstanding_purchase_qty"] += float(row["outstanding_purchase_qty"] or 0)
        division = item["division_breakdown"].setdefault(row["company_no"], {
            "company_no": row["company_no"],
            "division": COMPANY_LABELS.get(row["company_no"], row["company_no"]),
            "sales_count": 0,
            "sales_count_12m": 0,
            "sales_quantity": 0.0,
            "sales_quantity_12m": 0.0,
            "current_stock": 0.0,
        })
        division["current_stock"] += float(row["current_stock"] or 0)
        fetched_at = row["stock_fetched_at"]
        if fetched_at and (
            not item.get("stock_fetched_at") or fetched_at > item["stock_fetched_at"]
        ):
            item["stock_fetched_at"] = fetched_at

    group_rows = db.execute(text("""
        SELECT DISTINCT i.item_group_code AS code,
               COALESCE(ig.comment, i.item_group_code, 'Unknown') AS name
        FROM items i
        LEFT JOIN item_groups ig
          ON ig.company_no = i.company_no
         AND ig.code = i.item_group_code
        WHERE i.company_no = :master_company_no
        ORDER BY name
    """), {"master_company_no": master_company_no}).mappings().all()
    groups = [
        {"code": row["code"] or "", "name": row["name"] or "Unknown"}
        for row in group_rows
    ]
    latest_stock = db.execute(text(f"""
        SELECT MAX(s.fetched_at)
        FROM item_stock_status s
        WHERE {stock_company_filter}
    """), stock_params).scalar()
    sales_coverage = db.execute(text(f"""
        SELECT MIN(f.transaction_date), MAX(f.transaction_date)
        FROM fact_sales_lines f
        WHERE {sales_company_filter}
          {sales_scope}
    """), sales_params).one()

    result = []
    for item in by_item.values():
        item["division_breakdown"] = sorted(
            item["division_breakdown"].values(),
            key=lambda entry: entry["company_no"],
        )
        item.update(classify_item(
            item,
            low_frequency_max=low_frequency_max,
            active_min_sales_12m=active_min_sales_12m,
            dormant_months=dormant_months,
            obsolete_months=obsolete_months,
        ))
        result.append(item)

    pairs = get_duplicate_pairs(result)
    best_by_code: dict[str, dict[str, Any]] = {}
    for pair in pairs:
        if pair["score"] < 60:
            continue
        for code, other in (
            (pair["item_code_a"], pair["item_code_b"]),
            (pair["item_code_b"], pair["item_code_a"]),
        ):
            current = best_by_code.get(code)
            if not current or pair["score"] > current["score"]:
                best_by_code[code] = {
                    "score": pair["score"],
                    "other": other,
                    "matching": pair["matching_attributes"],
                    "conflicts": pair["conflicting_attributes"],
                    "master": pair["suggested_master_item_code"],
                }

    for item in result:
        best = best_by_code.get(item["item_code"])
        if best:
            item["best_duplicate_item_code"] = best["other"]
            item["best_duplicate_score"] = best["score"]
            item["duplicate_matching_attributes"] = best["matching"]
            item["duplicate_conflicting_attributes"] = best["conflicts"]
            item["suggested_master_item_code"] = best["master"]
        else:
            item["best_duplicate_item_code"] = None
            item["best_duplicate_score"] = None
            item["duplicate_matching_attributes"] = []
            item["duplicate_conflicting_attributes"] = []
            item["suggested_master_item_code"] = None
        item.update(classify_item(
            item,
            low_frequency_max=low_frequency_max,
            active_min_sales_12m=active_min_sales_12m,
            dormant_months=dormant_months,
            obsolete_months=obsolete_months,
        ))
        item.pop("stock_fetched_at", None)

    return (
        result,
        groups,
        latest_stock.isoformat() if latest_stock else None,
        sales_coverage[0].isoformat() if sales_coverage[0] else None,
        sales_coverage[1].isoformat() if sales_coverage[1] else None,
    )


def filter_and_sort_items(
    rows: list[dict[str, Any]],
    *,
    search: str = "",
    item_group: str = "",
    classification: str = "",
    recommendation: str = "",
    stock_filter: str = "all",
    activity_period: str = "all",
    sort_by: str = "item_code",
    sort_dir: str = "asc",
) -> list[dict[str, Any]]:
    search_value = search.strip().casefold()
    result = []
    today = date.today()
    recent_cutoffs = {
        "12m": _month_cutoff(today, 12),
        "24m": _month_cutoff(today, 24),
        "36m": _month_cutoff(today, 36),
    }
    for row in rows:
        if search_value and search_value not in " ".join((
            row.get("item_code") or "",
            row.get("alternative_code") or "",
            row.get("item_description") or "",
        )).casefold():
            continue
        if item_group == _UNGROUPED_ITEM_GROUP_FILTER:
            if row.get("item_group_code"):
                continue
        elif item_group and (row.get("item_group_code") or "") != item_group:
            continue
        if classification and classification not in row.get("classification_flags", []):
            continue
        if recommendation and row.get("migration_recommendation") != recommendation:
            continue
        stock = float(row.get("current_stock") or 0)
        if stock_filter == "available" and stock <= 0:
            continue
        if stock_filter == "zero" and stock > 0:
            continue
        if stock_filter == "commitments" and not (
            float(row.get("outstanding_sales_qty") or 0) > 0
            or float(row.get("outstanding_purchase_qty") or 0) > 0
        ):
            continue
        if activity_period == "no-sales" and int(row.get("lifetime_sales_count") or 0) > 0:
            continue
        last_sale = row.get("last_sale_date")
        if isinstance(last_sale, str):
            try:
                last_sale = date.fromisoformat(last_sale[:10])
            except ValueError:
                last_sale = None
        if activity_period in recent_cutoffs and (
            not last_sale or last_sale < recent_cutoffs[activity_period]
        ):
            continue
        if activity_period == "over36m" and (
            not last_sale or last_sale >= recent_cutoffs["36m"]
        ):
            continue
        result.append(row)

    allowed_sorts = {
        "item_code", "alternative_code", "item_description", "item_group_name",
        "current_stock", "last_sale_date", "lifetime_sales_count",
        "lifetime_sales_quantity", "sales_count_12m", "sales_quantity_12m",
        "sales_quantity_24m", "sales_value_12m", "last_movement_date",
        "last_purchase_date", "classification", "migration_recommendation",
        "best_duplicate_score", "best_duplicate_item_code",
        "classification_flags", "flag_reason", "recommendation_reason",
    }
    key = sort_by if sort_by in allowed_sorts else "item_code"

    def sort_value(row: dict[str, Any]) -> tuple[bool, Any]:
        value = row.get(key)
        if value is None:
            return True, ""
        if isinstance(value, str):
            return False, value.casefold()
        return False, value

    result.sort(key=sort_value, reverse=sort_dir.lower() == "desc")
    return result
