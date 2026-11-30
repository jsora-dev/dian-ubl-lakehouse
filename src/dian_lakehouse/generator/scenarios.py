"""Fiscal edge-case scenario profiles and controlled XML corruption helpers."""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from dian_lakehouse.ingestion.models import CurrencyCode


class ScenarioKind(StrEnum):
    """Guaranteed fiscal edge-case archetypes for synthetic UBL 2.1 generation."""

    COP_MIXED_IVA_WITHHOLDINGS = "COP_MIXED_IVA_WITHHOLDINGS"
    COP_FULL_DISCOUNT_AND_ROUNDING = "COP_FULL_DISCOUNT_AND_ROUNDING"
    USD_HOLIDAY_INVOICE = "USD_HOLIDAY_INVOICE"
    USD_WEEKEND_INVOICE = "USD_WEEKEND_INVOICE"
    USD_YEAR_END_INVOICE = "USD_YEAR_END_INVOICE"
    COP_STANDARD_INVOICE = "COP_STANDARD_INVOICE"
    USD_BUSINESS_DAY_INVOICE = "USD_BUSINESS_DAY_INVOICE"
    CREDIT_NOTE_FULL_REVERSAL = "CREDIT_NOTE_FULL_REVERSAL"
    CREDIT_NOTE_PARTIAL_ADJUSTMENT = "CREDIT_NOTE_PARTIAL_ADJUSTMENT"


class MalformedKind(StrEnum):
    """Controlled malformed/invalid XML scenarios for quarantine testing."""

    TRUNCATED_XML = "TRUNCATED_XML"
    INVALID_NAMESPACE = "INVALID_NAMESPACE"
    MISSING_MONETARY_TOTAL = "MISSING_MONETARY_TOTAL"


@dataclass(frozen=True, slots=True)
class MandatoryInvoiceSeedSpec:
    """Deterministic blueprint for mandatory edge-case invoices in every batch."""

    scenario: ScenarioKind
    currency_code: CurrencyCode
    preferred_date: date
    include_all_iva_rates: bool
    force_full_discount_line: bool
    force_odd_rounding_quantities: bool
    include_withholdings: bool


MANDATORY_EDGE_INVOICES_2025: tuple[MandatoryInvoiceSeedSpec, ...] = (
    MandatoryInvoiceSeedSpec(
        scenario=ScenarioKind.COP_MIXED_IVA_WITHHOLDINGS,
        currency_code="COP",
        preferred_date=date(2025, 2, 12),  # Wednesday business day
        include_all_iva_rates=True,
        force_full_discount_line=False,
        force_odd_rounding_quantities=False,
        include_withholdings=True,
    ),
    MandatoryInvoiceSeedSpec(
        scenario=ScenarioKind.COP_FULL_DISCOUNT_AND_ROUNDING,
        currency_code="COP",
        preferred_date=date(2025, 3, 18),  # Tuesday business day
        include_all_iva_rates=True,
        force_full_discount_line=True,
        force_odd_rounding_quantities=True,
        include_withholdings=True,
    ),
    MandatoryInvoiceSeedSpec(
        scenario=ScenarioKind.USD_HOLIDAY_INVOICE,
        currency_code="USD",
        preferred_date=date(2025, 1, 6),  # Reyes Magos (Ley Emiliani Monday)
        include_all_iva_rates=False,
        force_full_discount_line=False,
        force_odd_rounding_quantities=True,
        include_withholdings=False,
    ),
    MandatoryInvoiceSeedSpec(
        scenario=ScenarioKind.USD_HOLIDAY_INVOICE,
        currency_code="USD",
        preferred_date=date(2025, 7, 20),  # Independencia (Sunday holiday)
        include_all_iva_rates=True,
        force_full_discount_line=False,
        force_odd_rounding_quantities=False,
        include_withholdings=True,
    ),
    MandatoryInvoiceSeedSpec(
        scenario=ScenarioKind.USD_WEEKEND_INVOICE,
        currency_code="USD",
        preferred_date=date(2025, 5, 10),  # Saturday
        include_all_iva_rates=False,
        force_full_discount_line=False,
        force_odd_rounding_quantities=False,
        include_withholdings=False,
    ),
    MandatoryInvoiceSeedSpec(
        scenario=ScenarioKind.USD_YEAR_END_INVOICE,
        currency_code="USD",
        preferred_date=date(2025, 12, 31),  # Year-end closing
        include_all_iva_rates=True,
        force_full_discount_line=False,
        force_odd_rounding_quantities=True,
        include_withholdings=True,
    ),
)

ODD_ROUNDING_QUANTITIES: tuple[Decimal, ...] = (
    Decimal("1.3333"),
    Decimal("2.6667"),
    Decimal("3.1250"),
    Decimal("7.1500"),
)

_MONETARY_TOTAL_BLOCK_RE = re.compile(
    rb"\s*<cac:LegalMonetaryTotal>.*?</cac:LegalMonetaryTotal>",
    flags=re.DOTALL,
)


def build_malformed_xml_bytes(valid_xml_bytes: bytes, kind: MalformedKind) -> bytes:
    """Derive a deterministic malformed or contract-invalid XML payload from valid bytes."""
    if kind is MalformedKind.TRUNCATED_XML:
        cutoff = max(120, len(valid_xml_bytes) // 2)
        return valid_xml_bytes[:cutoff] + b"\n  <cac:LegalMonetaryTo"

    if kind is MalformedKind.INVALID_NAMESPACE:
        replaced = valid_xml_bytes.replace(
            b"urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
            b"urn:synthetic:broken:ubl:schema:xsd:UnknownInvoice-99",
            1,
        )
        return replaced

    if kind is MalformedKind.MISSING_MONETARY_TOTAL:
        stripped, count = _MONETARY_TOTAL_BLOCK_RE.subn(b"", valid_xml_bytes, count=1)
        if count == 0:
            raise ValueError("Source XML did not contain a <cac:LegalMonetaryTotal> block.")
        return stripped

    raise ValueError(f"Unsupported MalformedKind: {kind}")
