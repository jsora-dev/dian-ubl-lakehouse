"""Synthetic DIAN UBL 2.1 XML invoice and credit note generation."""

from dian_lakehouse.generator.catalog import (
    COLOMBIAN_HOLIDAYS_2025,
    COLOMBIAN_HOLIDAYS_2025_SET,
    SYNTHETIC_CUSTOMERS,
    SYNTHETIC_ITEMS,
    SYNTHETIC_NIT_MAX,
    SYNTHETIC_NIT_MIN,
    SYNTHETIC_SUPPLIERS,
    SyntheticItemSpec,
    SyntheticPartySpec,
    WithholdingRuleSpec,
    is_colombian_holiday_2025,
    is_non_business_day_co,
    make_synthetic_party,
)
from dian_lakehouse.generator.scenarios import (
    MANDATORY_EDGE_INVOICES_2025,
    MalformedKind,
    MandatoryInvoiceSeedSpec,
    ScenarioKind,
    build_malformed_xml_bytes,
)
from dian_lakehouse.generator.ubl_generator import (
    GenerationSummary,
    build_sample_xml_payloads,
    build_ubl_xml_bytes,
    compute_synthetic_cufe,
    generate_synthetic_batch,
    generate_synthetic_documents,
)

__all__ = [
    "COLOMBIAN_HOLIDAYS_2025",
    "COLOMBIAN_HOLIDAYS_2025_SET",
    "MANDATORY_EDGE_INVOICES_2025",
    "SYNTHETIC_CUSTOMERS",
    "SYNTHETIC_ITEMS",
    "SYNTHETIC_NIT_MAX",
    "SYNTHETIC_NIT_MIN",
    "SYNTHETIC_SUPPLIERS",
    "GenerationSummary",
    "MalformedKind",
    "MandatoryInvoiceSeedSpec",
    "ScenarioKind",
    "SyntheticItemSpec",
    "SyntheticPartySpec",
    "WithholdingRuleSpec",
    "build_malformed_xml_bytes",
    "build_sample_xml_payloads",
    "build_ubl_xml_bytes",
    "compute_synthetic_cufe",
    "generate_synthetic_batch",
    "generate_synthetic_documents",
    "is_colombian_holiday_2025",
    "is_non_business_day_co",
    "make_synthetic_party",
]
