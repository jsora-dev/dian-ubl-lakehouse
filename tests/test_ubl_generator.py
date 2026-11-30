"""Unit tests for deterministic DIAN UBL 2.1 synthetic XML generation."""

import random
from datetime import date, time
from decimal import Decimal
from pathlib import Path

import pytest

from dian_lakehouse.generator import (
    COLOMBIAN_HOLIDAYS_2025,
    SYNTHETIC_CUSTOMERS,
    SYNTHETIC_NIT_MAX,
    SYNTHETIC_NIT_MIN,
    SYNTHETIC_SUPPLIERS,
    GenerationSummary,
    MalformedKind,
    build_malformed_xml_bytes,
    build_sample_xml_payloads,
    build_ubl_xml_bytes,
    compute_synthetic_cufe,
    generate_synthetic_batch,
    generate_synthetic_documents,
    is_colombian_holiday_2025,
    is_non_business_day_co,
    make_synthetic_party,
)
from dian_lakehouse.ingestion import (
    InvoiceLineModel,
    PartyModel,
    TaxSubtotalModel,
    UblDocumentModel,
    compute_dian_dv,
    parse_ubl_xml_bytes,
)


def test_generate_synthetic_documents_is_deterministic_and_isolated() -> None:
    """Same seed must yield identical models without mutating global random state."""
    random.seed(999)
    state_before = random.getstate()
    batch_first = generate_synthetic_documents(count=24, seed=2025)
    state_after = random.getstate()
    batch_second = generate_synthetic_documents(count=24, seed=2025)
    batch_other_seed = generate_synthetic_documents(count=24, seed=2026)

    assert state_after == state_before
    assert batch_first == batch_second
    assert [doc.document_uuid for doc in batch_first] != [
        doc.document_uuid for doc in batch_other_seed
    ]


def test_sample_xml_files_match_generator_byte_for_byte_and_use_utf8_lf(
    sample_xml_dir: Path,
) -> None:
    """Versioned data/sample XML files must match seed=2025 output with UTF-8 LF."""
    expected_payloads = build_sample_xml_payloads(seed=2025)
    actual_files = {path.name: path.read_bytes() for path in sample_xml_dir.iterdir()}

    assert set(actual_files.keys()) == set(expected_payloads.keys())
    for filename, expected_bytes in expected_payloads.items():
        raw = actual_files[filename]
        assert raw == expected_bytes
        assert not raw.startswith(b"\xef\xbb\xbf")
        assert b"\r\n" not in raw
        raw.decode("utf-8")


def test_generate_synthetic_batch_counts_and_idempotency(
    deterministic_batch: tuple[GenerationSummary, Path],
    tmp_path: Path,
) -> None:
    """Batch writer must emit exact invoice, credit note, and malformed file counts."""
    summary, batch_dir = deterministic_batch
    assert summary.total_valid_documents == 16
    assert summary.invoices_count + summary.credit_notes_count == 16
    assert summary.credit_notes_count >= 2
    assert summary.malformed_count == 3

    first_snapshot = {path.name: path.read_bytes() for path in sorted(batch_dir.glob("*.xml"))}
    assert len(first_snapshot) == 19
    assert sum(name.startswith("inv_") for name in first_snapshot) == summary.invoices_count
    assert sum(name.startswith("cn_") for name in first_snapshot) == summary.credit_notes_count
    assert sum(name.startswith("malformed_") for name in first_snapshot) == 3

    rerun_summary = generate_synthetic_batch(
        batch_dir,
        count=16,
        seed=2025,
        include_malformed=True,
    )
    second_snapshot = {path.name: path.read_bytes() for path in sorted(batch_dir.glob("*.xml"))}
    assert rerun_summary == summary
    assert second_snapshot == first_snapshot

    single_dir = tmp_path / "single_doc"
    single_summary = generate_synthetic_batch(single_dir, count=1, seed=2025)
    assert single_summary.invoices_count == 1
    assert single_summary.credit_notes_count == 0
    assert single_summary.malformed_count == 0

    pair_dir = tmp_path / "pair_docs"
    pair_summary = generate_synthetic_batch(pair_dir, count=2, seed=2025)
    assert pair_summary.invoices_count == 1
    assert pair_summary.credit_notes_count == 1


@pytest.mark.parametrize("invalid_nit", [900_123_456, 999_000_000, 999_000_100, -5])
def test_synthetic_catalog_enforces_fictitious_nit_range_and_dian_dv(invalid_nit: int) -> None:
    """Synthetic catalog must forbid NITs outside reserved 999000001-999000099 range."""
    with pytest.raises(ValueError, match="must stay within"):
        make_synthetic_party(invalid_nit, "EMPRESA FUERA DE RANGO S.A.S.")

    for party in (*SYNTHETIC_SUPPLIERS, *SYNTHETIC_CUSTOMERS):
        assert party.nit.isdigit()
        assert SYNTHETIC_NIT_MIN <= int(party.nit) <= SYNTHETIC_NIT_MAX
        assert party.dv == compute_dian_dv(party.nit)


def test_colombian_holidays_2025_and_non_business_day_helpers() -> None:
    """Verify all 17 official 2025 Colombian holidays and weekend TRM detection."""
    assert len(COLOMBIAN_HOLIDAYS_2025) == 17
    assert len(set(COLOMBIAN_HOLIDAYS_2025)) == 17

    for holiday in (
        date(2025, 1, 1),
        date(2025, 1, 6),
        date(2025, 4, 17),
        date(2025, 4, 18),
        date(2025, 6, 30),
        date(2025, 7, 20),
        date(2025, 12, 25),
    ):
        assert is_colombian_holiday_2025(holiday) is True
        assert is_non_business_day_co(holiday) is True

    saturday = date(2025, 5, 10)
    sunday = date(2025, 5, 11)
    assert is_colombian_holiday_2025(saturday) is False
    assert is_non_business_day_co(saturday) is True
    assert is_non_business_day_co(sunday) is True

    business_wednesday = date(2025, 2, 12)
    assert is_colombian_holiday_2025(business_wednesday) is False
    assert is_non_business_day_co(business_wednesday) is False


def test_mandatory_fiscal_edge_cases_and_credit_note_linkage() -> None:
    """Every standard synthetic batch must cover multi-IVA, discounts, USD dates, and CNs."""
    docs = generate_synthetic_documents(count=30, seed=2025)
    invoices = [doc for doc in docs if doc.document_type == "INVOICE"]
    credit_notes = [doc for doc in docs if doc.document_type == "CREDIT_NOTE"]
    invoices_by_id = {inv.document_id: inv for inv in invoices}

    assert any(
        {sub.tax_percent for sub in inv.tax_subtotals}
        == {Decimal("0.000000"), Decimal("5.000000"), Decimal("19.000000")}
        for inv in invoices
    )
    assert any(
        ln.line_allowance_amount > Decimal("0.00")
        and ln.line_extension_amount == Decimal("0.00")
        and ln.tax_amount == Decimal("0.00")
        for inv in invoices
        for ln in inv.lines
    )
    assert any(
        ln.quantity != ln.quantity.to_integral_value() for inv in invoices for ln in inv.lines
    )

    usd_dates = {inv.issue_date for inv in invoices if inv.currency_code == "USD"}
    assert date(2025, 1, 6) in usd_dates
    assert date(2025, 7, 20) in usd_dates
    assert date(2025, 5, 10) in usd_dates
    assert date(2025, 12, 31) in usd_dates

    has_full_reversal = False
    has_partial_adjustment = False
    for cn in credit_notes:
        assert cn.referenced_document_id in invoices_by_id
        ref_inv = invoices_by_id[cn.referenced_document_id]
        assert cn.referenced_document_uuid == ref_inv.document_uuid
        assert cn.currency_code == ref_inv.currency_code
        assert cn.issue_date >= ref_inv.issue_date
        if cn.payable_amount == ref_inv.payable_amount:
            has_full_reversal = True
        elif Decimal("0.00") < cn.payable_amount < ref_inv.payable_amount:
            has_partial_adjustment = True

    assert has_full_reversal is True
    assert has_partial_adjustment is True


def test_generated_withholdings_use_exact_bases_and_do_not_reduce_payable() -> None:
    """ReteIVA ('05') must apply on IVA; ReteFuente/ReteICA ('06'/'07') on subtotal."""
    docs = generate_synthetic_documents(count=280, seed=2025)
    observed_schemes: set[str] = set()

    for doc in docs:
        assert doc.payable_amount == doc.tax_inclusive_amount - doc.allowance_total_amount
        for wht in doc.withholdings:
            observed_schemes.add(wht.tax_scheme_code)
            if wht.tax_scheme_code == "05":
                assert wht.taxable_amount == doc.total_iva_amount
                assert wht.tax_percent == Decimal("15.000000")
            else:
                assert wht.tax_scheme_code in {"06", "07"}
                assert wht.taxable_amount == doc.line_extension_amount

    assert observed_schemes == {"05", "06", "07"}


def test_generator_validation_errors_malformed_helpers_and_xml_escaping() -> None:
    """Verify parameter validation, malformed builders, and XML entity escaping."""
    with pytest.raises(ValueError, match="count must be >= 1"):
        generate_synthetic_documents(count=0)

    with pytest.raises(ValueError, match="end_date"):
        generate_synthetic_documents(
            count=5,
            start_date=date(2025, 6, 10),
            end_date=date(2025, 6, 1),
        )

    cufe = compute_synthetic_cufe(
        document_type="INVOICE",
        document_id="SETT2025999999",
        issue_date=date(2025, 3, 15),
        issue_time=time(10, 30, 0),
        supplier_nit="999000001",
        customer_nit="999000011",
        line_extension_amount=Decimal("1000.00"),
        total_iva_amount=Decimal("190.00"),
        payable_amount=Decimal("1190.00"),
        currency_code="COP",
        seed=2025,
    )
    assert len(cufe) == 96
    assert all(ch in "0123456789abcdef" for ch in cufe)

    escaped_doc = UblDocumentModel(
        document_type="INVOICE",
        type_code="01",
        document_id="SETT2025999999",
        document_uuid=cufe,
        issue_date=date(2025, 3, 15),
        issue_time=time(10, 30, 0),
        currency_code="COP",
        supplier=PartyModel(
            nit="999000001",
            dv=compute_dian_dv("999000001"),
            legal_name="PROVEEDOR SINTETICO I&D <NORTE> \"DEMO\" 'A'",
        ),
        customer=PartyModel(
            nit="999000011",
            dv=compute_dian_dv("999000011"),
            legal_name="CLIENTE SINTETICO & ASOCIADOS S.A.S.",
        ),
        lines=[
            InvoiceLineModel(
                line_id="1",
                item_code="SRV-ESC-001",
                item_description="SOPORTE <CRITICO> & MONITOREO '24/7' \"SINTETICO\"",
                quantity=Decimal("1.0000"),
                unit_price=Decimal("1000.0000"),
                line_extension_amount=Decimal("1000.00"),
                tax_percent=Decimal("19.000000"),
                tax_amount=Decimal("190.00"),
            )
        ],
        tax_subtotals=[
            TaxSubtotalModel(
                tax_percent=Decimal("19.000000"),
                taxable_amount=Decimal("1000.00"),
                tax_amount=Decimal("190.00"),
            )
        ],
        line_extension_amount=Decimal("1000.00"),
        tax_exclusive_amount=Decimal("1000.00"),
        tax_inclusive_amount=Decimal("1190.00"),
        payable_amount=Decimal("1190.00"),
        total_iva_amount=Decimal("190.00"),
    )
    serialized = build_ubl_xml_bytes(escaped_doc)
    roundtripped = parse_ubl_xml_bytes(serialized, source_name="escaped.xml")
    assert roundtripped == escaped_doc

    stripped = build_malformed_xml_bytes(serialized, MalformedKind.MISSING_MONETARY_TOTAL)
    with pytest.raises(ValueError, match="LegalMonetaryTotal"):
        build_malformed_xml_bytes(stripped, MalformedKind.MISSING_MONETARY_TOTAL)
