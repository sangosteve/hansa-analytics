"""Item rationalisation analysis and formatted Excel exports."""

from __future__ import annotations

import html
import io
import re
import zipfile
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.services.item_rationalisation_service import (
    filter_and_sort_items,
    get_duplicate_pairs,
    load_item_analysis,
)

router = APIRouter(prefix="/api/item-rationalisation", tags=["Item Rationalisation"])

_EXPORT_HEADERS = [
    ("item_code", "Item Code"),
    ("alternative_code", "Alternative Code"),
    ("item_description", "Item Description"),
    ("item_group_name", "Item Group"),
    ("current_stock", "Current Stock"),
    ("last_sale_date", "Last Sale Date"),
    ("lifetime_sales_count", "Lifetime Sales Count"),
    ("lifetime_sales_quantity", "Lifetime Sales Quantity"),
    ("sales_count_12m", "Sales Count (12M)"),
    ("sales_quantity_12m", "Sales Quantity (12M)"),
    ("sales_quantity_24m", "Sales Quantity (24M)"),
    ("sales_value_12m", "Sales Value (12M)"),
    ("last_movement_date", "Last Movement Date"),
    ("last_purchase_date", "Last Purchase Date"),
    ("outstanding_sales_qty", "Outstanding Sales Qty"),
    ("outstanding_purchase_qty", "Outstanding Purchase Qty"),
    ("classification", "Classification"),
    ("classification_flags", "All Classification Flags"),
    ("flag_reason", "Flag Reason"),
    ("migration_recommendation", "Migration Recommendation"),
    ("recommendation_reason", "Recommendation Reason"),
    ("best_duplicate_item_code", "Best Duplicate Item Code"),
    ("best_duplicate_score", "Best Duplicate Similarity"),
    ("duplicate_matching_attributes", "Matching Attributes"),
    ("duplicate_conflicting_attributes", "Conflicting Attributes"),
    ("suggested_master_item_code", "Suggested Master Item Code"),
    ("division_breakdown", "Division Breakdown"),
]

_SORT_KEYS = {
    "item_code", "alternative_code", "item_description", "item_group_name",
    "current_stock", "last_sale_date", "lifetime_sales_count",
    "lifetime_sales_quantity", "sales_count_12m", "sales_quantity_12m",
    "sales_quantity_24m", "sales_value_12m", "last_movement_date",
    "last_purchase_date", "classification", "migration_recommendation",
    "best_duplicate_score", "best_duplicate_item_code",
    "classification_flags", "flag_reason", "recommendation_reason",
}
_EXPORT_TYPES = {
    "all", "filtered", "once-off", "buyout-candidates", "dormant",
    "potentially-obsolete", "no-sales-history", "duplicates", "recommendation",
}
_CONFIDENCE_LEVELS = {
    "all", "very-strong", "high", "possible", "low",
}


def _load(
    db: Session,
    company_nos: list[str] | None,
    low_frequency_max: int,
    active_min_sales_12m: int,
    dormant_months: int,
    obsolete_months: int,
) -> tuple[list[dict[str, Any]], list[dict[str, str]], str | None, str | None, str | None]:
    return load_item_analysis(
        db,
        company_nos,
        low_frequency_max=low_frequency_max,
        active_min_sales_12m=active_min_sales_12m,
        dormant_months=dormant_months,
        obsolete_months=obsolete_months,
    )


def _filter(
    rows: list[dict[str, Any]],
    *,
    search: str,
    item_group: str,
    classification: str,
    recommendation: str,
    stock_filter: str,
    activity_period: str,
    sort_by: str,
    sort_dir: str,
) -> list[dict[str, Any]]:
    return filter_and_sort_items(
        rows,
        search=search,
        item_group=item_group,
        classification=classification,
        recommendation=recommendation,
        stock_filter=stock_filter,
        activity_period=activity_period,
        sort_by=sort_by if sort_by in _SORT_KEYS else "item_code",
        sort_dir=sort_dir if sort_dir.lower() in {"asc", "desc"} else "asc",
    )


def _item_excel_rows(rows: list[dict[str, Any]]) -> list[list[Any]]:
    table = [[header for _, header in _EXPORT_HEADERS]]
    for row in rows:
        values: list[Any] = []
        for key, _ in _EXPORT_HEADERS:
            value = row.get(key)
            if isinstance(value, list):
                value = "; ".join(str(entry) for entry in value)
            elif key == "division_breakdown":
                value = "; ".join(
                    f"{division['division']}: sales {division['sales_quantity']:.2f}, "
                    f"stock {division['current_stock']:.2f}"
                    for division in value or []
                )
            values.append(value)
        table.append(values)
    return table


def _column_name(number: int) -> str:
    result = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        result = chr(65 + remainder) + result
    return result


def _excel_serial(value: Any) -> float | None:
    if isinstance(value, date):
        return (value - date(1899, 12, 30)).days
    if isinstance(value, str):
        try:
            parsed = date.fromisoformat(value[:10])
            return (parsed - date(1899, 12, 30)).days
        except ValueError:
            return None
    return None


def _xlsx_bytes(table: list[list[Any]], sheet_name: str = "Item Analysis") -> bytes:
    """Write a small standards-compliant xlsx workbook with no extra dependency."""
    if not table:
        table = [["No results"]]
    headers = [str(value) for value in table[0]]
    last_col = _column_name(max(1, len(headers)))
    last_row = max(1, len(table))

    date_columns = {
        index for index, header in enumerate(headers)
        if "date" in header.casefold()
    }
    quantity_columns = {
        index for index, header in enumerate(headers)
        if any(word in header.casefold() for word in (
            "stock", "quantity", "qty", "sales value", "similarity",
        ))
    }

    widths = []
    for col_index, header in enumerate(headers):
        max_len = len(header)
        for row in table[1:201]:
            if col_index < len(row) and row[col_index] is not None:
                max_len = max(max_len, min(len(str(row[col_index])), 55))
        widths.append(min(max(max_len + 2, 12), 52))

    sheet_rows: list[str] = []
    for row_index, row in enumerate(table, start=1):
        cells = []
        for col_index, value in enumerate(row):
            ref = f"{_column_name(col_index + 1)}{row_index}"
            if row_index == 1:
                cells.append(
                    f'<c r="{ref}" s="1" t="inlineStr"><is><t xml:space="preserve">'
                    f'{html.escape(str(value or ""))}</t></is></c>'
                )
                continue
            if value is None or value == "":
                continue
            if col_index in date_columns:
                serial = _excel_serial(value)
                if serial is not None:
                    cells.append(f'<c r="{ref}" s="3"><v>{serial}</v></c>')
                    continue
            if isinstance(value, bool):
                cells.append(f'<c r="{ref}" t="b"><v>{1 if value else 0}</v></c>')
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                style = "2" if col_index in quantity_columns else "0"
                cells.append(f'<c r="{ref}" s="{style}"><v>{value}</v></c>')
            else:
                text_value = str(value)
                cells.append(
                    f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">'
                    f'{html.escape(text_value)}</t></is></c>'
                )
        sheet_rows.append(f'<row r="{row_index}">{"".join(cells)}</row>')

    cols = "".join(
        f'<col min="{index}" max="{index}" width="{width}" customWidth="1"/>'
        for index, width in enumerate(widths, start=1)
    )
    escaped_sheet = html.escape(re.sub(r"[\[\]:*?/\\]", " ", sheet_name)[:31])
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetViews><sheetView workbookViewId="0">'
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
        '</sheetView></sheetViews>'
        f'<cols>{cols}</cols><sheetData>{"".join(sheet_rows)}</sheetData>'
        f'<autoFilter ref="A1:{last_col}{last_row}"/>'
        '</worksheet>'
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="' + escaped_sheet +
        '" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<numFmts count="2"><numFmt numFmtId="164" '
        'formatCode="#,##0.00;[Red]-#,##0.00"/>'
        '<numFmt numFmtId="165" formatCode="yyyy-mm-dd"/></numFmts>'
        '<fonts count="2"><font><sz val="11"/><name val="Aptos"/></font>'
        '<font><b/><color rgb="FFFFFFFF"/><sz val="11"/><name val="Aptos"/></font></fonts>'
        '<fills count="3"><fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FF1F2937"/>'
        '<bgColor indexed="64"/></patternFill></fill></fills>'
        '<borders count="2"><border><left/><right/><top/><bottom/><diagonal/></border>'
        '<border><left style="thin"><color rgb="FFD1D5DB"/></left>'
        '<right style="thin"><color rgb="FFD1D5DB"/></right>'
        '<top style="thin"><color rgb="FFD1D5DB"/></top>'
        '<bottom style="thin"><color rgb="FFD1D5DB"/></bottom><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="4"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyAlignment="1">'
        '<alignment vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
        '<xf numFmtId="165" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
        '</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/>'
        '</cellStyles></styleSheet>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '</Types>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '</Relationships>'
    )

    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", root_rels)
        archive.writestr("xl/workbook.xml", workbook_xml)
        archive.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        archive.writestr("xl/styles.xml", styles_xml)
        archive.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return output.getvalue()


def _analysis_query_params(
    *,
    search: str,
    item_group: str,
    classification: str,
    recommendation: str,
    stock_filter: str,
    activity_period: str,
    sort_by: str,
    sort_dir: str,
    low_frequency_max: int,
    active_min_sales_12m: int,
    dormant_months: int,
    obsolete_months: int,
) -> dict[str, Any]:
    return {
        "search": search,
        "item_group": item_group,
        "classification": classification,
        "recommendation": recommendation,
        "stock_filter": stock_filter,
        "activity_period": activity_period,
        "sort_by": sort_by,
        "sort_dir": sort_dir,
        "low_frequency_max": low_frequency_max,
        "active_min_sales_12m": active_min_sales_12m,
        "dormant_months": dormant_months,
        "obsolete_months": obsolete_months,
    }


@router.get("")
def get_item_rationalisation(
    company_nos: list[str] | None = Query(default=None),
    search: str = Query(default="", max_length=200),
    item_group: str = Query(default=""),
    classification: str = Query(default=""),
    recommendation: str = Query(default=""),
    stock_filter: str = Query(default="all"),
    activity_period: str = Query(default="all"),
    sort_by: str = Query(default="item_code"),
    sort_dir: str = Query(default="asc"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=10, le=200),
    low_frequency_max: int = Query(default=3, ge=1, le=20),
    active_min_sales_12m: int = Query(default=2, ge=1, le=20),
    dormant_months: int = Query(default=24, ge=1, le=120),
    obsolete_months: int = Query(default=36, ge=1, le=240),
    db: Session = Depends(get_db),
):
    rows, groups, stock_as_of, sales_history_start, sales_history_end = _load(
        db, company_nos, low_frequency_max, active_min_sales_12m,
        dormant_months, obsolete_months,
    )
    filtered = _filter(
        rows,
        search=search,
        item_group=item_group,
        classification=classification,
        recommendation=recommendation,
        stock_filter=stock_filter,
        activity_period=activity_period,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )
    start = (page - 1) * page_size
    return {
        "rows": filtered[start:start + page_size],
        "total": len(filtered),
        "page": page,
        "page_size": page_size,
        "groups": groups,
        "stock_as_of": stock_as_of,
        "sales_history_start": sales_history_start,
        "sales_history_end": sales_history_end,
        "data_notes": {
            "last_movement_date": "Latest recorded stock-updating invoice or delivery. Separate transfers and adjustments are not in this feed.",
            "last_purchase_date": "No supplier-purchase register is currently loaded in the app's Hansa reporting feed.",
            "sales_value_12m": "No selling-price amount is currently loaded in the app's Hansa reporting feed.",
            "internal_transfers": "Known internal customer codes are excluded from sales analysis.",
            "sales_history": (
                f"Loaded sales rows cover {sales_history_start or 'an unknown start'} through "
                f"{sales_history_end or 'an unknown end'}. Lifetime metrics use this loaded history."
            ),
        },
    }


@router.get("/duplicates")
def get_item_duplicates(
    company_nos: list[str] | None = Query(default=None),
    confidence: str = Query(default="all"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=10, le=200),
    low_frequency_max: int = Query(default=3, ge=1, le=20),
    active_min_sales_12m: int = Query(default=2, ge=1, le=20),
    dormant_months: int = Query(default=24, ge=1, le=120),
    obsolete_months: int = Query(default=36, ge=1, le=240),
    db: Session = Depends(get_db),
):
    rows, _, _, _, _ = _load(
        db, company_nos, low_frequency_max, active_min_sales_12m,
        dormant_months, obsolete_months,
    )
    pairs = get_duplicate_pairs(rows)
    if confidence not in _CONFIDENCE_LEVELS:
        confidence = "all"
    if confidence != "all":
        wanted = {
            "very-strong": "Very Strong Match",
            "high": "High Probability",
            "possible": "Possible Duplicate",
            "low": "Low Confidence",
        }[confidence]
        pairs = [pair for pair in pairs if pair["confidence"] == wanted]
    start = (page - 1) * page_size
    return {
        "pairs": pairs[start:start + page_size],
        "total": len(pairs),
        "page": page,
        "page_size": page_size,
    }


@router.get("/export.xlsx")
def export_item_rationalisation(
    export_type: str = Query(default="filtered"),
    company_nos: list[str] | None = Query(default=None),
    search: str = Query(default="", max_length=200),
    item_group: str = Query(default=""),
    classification: str = Query(default=""),
    recommendation: str = Query(default=""),
    stock_filter: str = Query(default="all"),
    activity_period: str = Query(default="all"),
    sort_by: str = Query(default="item_code"),
    sort_dir: str = Query(default="asc"),
    confidence: str = Query(default="all"),
    low_frequency_max: int = Query(default=3, ge=1, le=20),
    active_min_sales_12m: int = Query(default=2, ge=1, le=20),
    dormant_months: int = Query(default=24, ge=1, le=120),
    obsolete_months: int = Query(default=36, ge=1, le=240),
    db: Session = Depends(get_db),
):
    if export_type not in _EXPORT_TYPES:
        export_type = "filtered"
    rows, _, _, _, _ = _load(
        db, company_nos, low_frequency_max, active_min_sales_12m,
        dormant_months, obsolete_months,
    )
    sheet_name = "Item Analysis"
    if export_type == "duplicates":
        pairs = get_duplicate_pairs(rows)
        if confidence not in _CONFIDENCE_LEVELS:
            confidence = "all"
        if confidence != "all":
            wanted = {
                "very-strong": "Very Strong Match",
                "high": "High Probability",
                "possible": "Possible Duplicate",
                "low": "Low Confidence",
            }[confidence]
            pairs = [pair for pair in pairs if pair["confidence"] == wanted]
        headers = [
            "Duplicate Group Reference", "Item Code A", "Item Description A",
            "Alternative Code A", "Stock A", "Lifetime Sales Count A",
            "Sales Quantity (24M) A", "Last Sale A", "Item Code B",
            "Item Description B", "Alternative Code B", "Stock B",
            "Lifetime Sales Count B", "Sales Quantity (24M) B", "Last Sale B",
            "Similarity Score", "Confidence", "Matching Attributes",
            "Conflicting Attributes", "Suggested Master Item Code",
        ]
        table = [headers]
        for pair in pairs:
            table.append([
                pair["duplicate_group_ref"], pair["item_code_a"],
                pair["item_description_a"], pair["alternative_code_a"],
                pair["current_stock_a"], pair["lifetime_sales_count_a"],
                pair["sales_quantity_24m_a"], pair["last_sale_date_a"],
                pair["item_code_b"], pair["item_description_b"],
                pair["alternative_code_b"], pair["current_stock_b"],
                pair["lifetime_sales_count_b"], pair["sales_quantity_24m_b"],
                pair["last_sale_date_b"], pair["score"], pair["confidence"],
                "; ".join(pair["matching_attributes"]),
                "; ".join(pair["conflicting_attributes"]),
                pair["suggested_master_item_code"],
            ])
        sheet_name = "Potential Duplicates"
    else:
        if export_type == "all":
            export_rows = rows
        elif export_type == "filtered":
            export_rows = _filter(
                rows,
                search=search,
                item_group=item_group,
                classification=classification,
                recommendation=recommendation,
                stock_filter=stock_filter,
                activity_period=activity_period,
                sort_by=sort_by,
                sort_dir=sort_dir,
            )
        elif export_type == "no-sales-history":
            export_rows = [
                row for row in rows
                if "No Sales History" in row["classification_flags"]
                or "Stock Only" in row["classification_flags"]
            ]
        elif export_type == "recommendation":
            wanted = recommendation or "RETAIN"
            export_rows = [
                row for row in rows
                if row["migration_recommendation"] == wanted
            ]
        else:
            wanted_flags = {
                "once-off": {"Once-Off"},
                "buyout-candidates": {"Buyout Candidate"},
                "dormant": {"Dormant"},
                "potentially-obsolete": {"Potentially Obsolete"},
            }.get(export_type, set())
            export_rows = [
                row for row in rows
                if wanted_flags.intersection(row["classification_flags"])
            ]
        table = _item_excel_rows(export_rows)

    body = _xlsx_bytes(table, sheet_name)
    filename = f"item-rationalisation-{export_type}-{date.today().isoformat()}.xlsx"
    return Response(
        content=body,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
