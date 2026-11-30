"""Security, Decimal precision, and fiscal validation tests for UBL 2.1 ingestion."""

import ast
import io
import logging
from collections.abc import Callable, Sequence
from datetime import date, time
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from dian_lakehouse.config import load_settings
from dian_lakehouse.generator import GenerationSummary, MalformedKind, build_malformed_xml_bytes
from dian_lakehouse.ingestion import (
    InvoiceLineModel,
    PartyModel,
    TaxSubtotalModel,
    UblDocumentModel,
    UblValidationError,
    WithholdingTaxModel,
    XmlParseError,
    compute_dian_dv,
    parse_ubl_xml_bytes,
    parse_ubl_xml_file,
)
from dian_lakehouse.logging_config import REDACTED_MARKER, redact_sensitive_text

LoggerSetupFn = Callable[[str, Sequence[str]], tuple[logging.Logger, io.StringIO]]

_FORBIDDEN_XML_MODULES: frozenset[str] = frozenset(
    {
        "xml",
        "xml.etree",
        "xml.etree.ElementTree",
        "xml.dom",
        "xml.dom.minidom",
        "xml.dom.pulldom",
        "xml.sax",
        "xml.parsers.expat",
        "lxml",
        "lxml.etree",
    }
)


def test_ubl_parser_imports_defusedxml_exclusively(repo_root: Path) -> None:
    """Ensure ubl_parser.py uses defusedxml and never imports unsafe XML parsers."""
    parser_source = (
        repo_root / "src" / "dian_lakehouse" / "ingestion" / "ubl_parser.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(parser_source)

    imported_modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_modules.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported_modules.add(node.module)

    assert "defusedxml" in imported_modules
    for mod in imported_modules:
        assert mod not in _FORBIDDEN_XML_MODULES
        assert not mod.startswith(("xml.", "lxml."))


def test_parser_blocks_xxe_billion_laughs_and_dtd_declarations(
    sample_cop_invoice_bytes: bytes,
) -> None:
    """Verify XXE, entity expansion, and bare DOCTYPE/DTD prologs (M-02) raise XmlParseError."""
    valid_text = sample_cop_invoice_bytes.decode("utf-8")
    xml_header = '<?xml version="1.0" encoding="UTF-8"?>\n'

    xxe_file_payload = (
        xml_header
        + '<!DOCTYPE foo [ <!ELEMENT foo ANY > <!ENTITY xxe SYSTEM "file:///etc/passwd" >]>\n'
        + '<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2" '
        + 'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">'
        + "<cbc:ID>&xxe;</cbc:ID></Invoice>"
    ).encode("utf-8")

    xxe_http_payload = (
        xml_header
        + '<!DOCTYPE foo [ <!ENTITY ext SYSTEM "http://127.0.0.1:9999/xxe.dtd" >]>\n'
        + '<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2">'
        + "&ext;</Invoice>"
    ).encode("utf-8")

    billion_laughs_payload = (
        xml_header
        + '<!DOCTYPE lolz [ <!ENTITY lol "lol"> '
        + '<!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;"> ]>\n'
        + '<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2">'
        + "&lol2;</Invoice>"
    ).encode("utf-8")

    external_dtd_without_entity = valid_text.replace(
        xml_header,
        f'{xml_header}<!DOCTYPE Invoice SYSTEM "http://127.0.0.1:9999/ubl.dtd">\n',
        1,
    ).encode("utf-8")

    internal_dtd_without_entity = valid_text.replace(
        xml_header,
        f"{xml_header}<!DOCTYPE Invoice [ <!ELEMENT Invoice ANY> ]>\n",
        1,
    ).encode("utf-8")

    for name, payload in (
        ("xxe_file.xml", xxe_file_payload),
        ("xxe_http.xml", xxe_http_payload),
        ("billion_laughs.xml", billion_laughs_payload),
        ("external_dtd_m02.xml", external_dtd_without_entity),
        ("internal_dtd_m02.xml", internal_dtd_without_entity),
    ):
        with pytest.raises(XmlParseError):
            parse_ubl_xml_bytes(payload, source_name=name)


def test_parser_rejects_empty_truncated_invalid_utf8_and_missing_file(
    sample_xml_dir: Path,
    tmp_path: Path,
) -> None:
    """Unreadable, empty, truncated, or non-UTF8 payloads must raise XmlParseError."""
    with pytest.raises(XmlParseError, match="Empty XML"):
        parse_ubl_xml_bytes(b"", source_name="empty.xml")

    with pytest.raises(XmlParseError, match="Empty XML"):
        parse_ubl_xml_bytes(b"   \n\t  ", source_name="blank.xml")

    with pytest.raises(XmlParseError):
        parse_ubl_xml_bytes(b"\xff\xfe\x00\x00corrupt", source_name="bad_utf8.xml")

    with pytest.raises(XmlParseError):
        parse_ubl_xml_file(sample_xml_dir / "malformed_truncated.xml")

    with pytest.raises(XmlParseError, match="Unable to read XML file"):
        parse_ubl_xml_file(tmp_path / "missing_invoice.xml")


def test_settings_defaults_secret_masking_and_token_normalization(
    isolated_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Settings must use relative defaults, mask SecretStr, and ignore placeholders."""
    assert isolated_env.is_dir()
    defaults = load_settings()
    assert defaults.socrata_app_token is None
    assert defaults.effective_socrata_token() is None
    assert not defaults.duckdb_path.is_absolute()
    assert not defaults.raw_xml_dir.is_absolute()
    assert defaults.duckdb_path == Path("data/processed/lakehouse.duckdb")
    assert defaults.raw_xml_dir == Path("data/raw/ubl_xml")

    monkeypatch.setenv("SOCRATA_APP_TOKEN", "your_optional_token_here")
    assert load_settings().effective_socrata_token() is None

    monkeypatch.setenv("SOCRATA_APP_TOKEN", "   ")
    assert load_settings().effective_socrata_token() is None

    probe_marker = "synthetic-socrata-probe-98765"
    monkeypatch.setenv("SOCRATA_APP_TOKEN", f"  {probe_marker}  ")
    monkeypatch.setenv("LOG_LEVEL", " debug ")
    configured = load_settings()
    assert configured.effective_socrata_token() == probe_marker
    assert configured.log_level == "DEBUG"
    assert probe_marker not in repr(configured)
    assert probe_marker not in str(configured)
    assert probe_marker not in repr(configured.socrata_app_token)


def test_secret_redacting_filter_scrubs_messages_quoted_headers_and_exception_tracebacks(
    isolated_package_logger: LoggerSetupFn,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify M-01 and m-01: secrets and quoted headers never leak to caplog or stderr."""
    probe_configured = "configured-probe-alpha-111"
    probe_header_unregistered = "unregistered-probe-beta-222"

    caplog.set_level("DEBUG", logger="dian_lakehouse")
    logger, stderr_stream = isolated_package_logger("DEBUG", [probe_configured])

    logger.info("Using Socrata credential %s for batch", probe_configured)
    logger.warning(
        "Raw header X-App-Token: %s and env SOCRATA_APP_TOKEN=%s",
        probe_header_unregistered,
        probe_header_unregistered,
    )
    logger.error(
        "Quoted dict {'X-App-Token': '%s', \"socrata_app_token\": \"%s\"}",
        probe_header_unregistered,
        probe_header_unregistered,
    )

    try:
        raise ConnectionError(
            f"HTTP 403 rejected {probe_configured} with "
            f"{{'X-App-Token': '{probe_header_unregistered}'}}"
        )
    except ConnectionError:
        logger.exception("TRM endpoint request failed")

    rendered_stderr = stderr_stream.getvalue()
    assert REDACTED_MARKER in rendered_stderr
    assert REDACTED_MARKER in caplog.text
    assert probe_configured not in rendered_stderr
    assert probe_configured not in caplog.text
    assert probe_header_unregistered not in rendered_stderr
    assert probe_header_unregistered not in caplog.text

    # Longest-first secret normalization must prevent partial prefix leaks
    overlapped = redact_sensitive_text(
        "value=prefix_extended_999",
        secrets_to_redact=["prefix", "prefix_extended_999"],
    )
    assert overlapped == f"value={REDACTED_MARKER}"


@pytest.mark.parametrize(
    "bad_numeric",
    [
        100.0,
        0.19,
        True,
        False,
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
        "",
        "   ",
        "not-a-decimal",
        "100.009",
    ],
)
def test_models_reject_float_bool_non_finite_and_excess_scale(bad_numeric: object) -> None:
    """Monetary, quantity, and tax rate fields must reject float, bool, NaN/Inf, and bad scale."""
    with pytest.raises(ValidationError):
        WithholdingTaxModel(
            tax_scheme_code="06",
            tax_scheme_name="ReteFuente",
            tax_percent=Decimal("10.000000"),
            taxable_amount=bad_numeric,  # type: ignore[arg-type]
            tax_amount=Decimal("10.00"),
        )

    with pytest.raises(ValidationError):
        InvoiceLineModel(
            line_id="1",
            item_code="ITM-001",
            item_description="ITEM DE PRUEBA",
            quantity=Decimal("1.00001"),
            unit_price=Decimal("100.0000"),
            line_extension_amount=Decimal("100.00"),
            tax_percent=Decimal("19.000000"),
            tax_amount=Decimal("19.00"),
        )


def test_dian_modulo_11_check_digit_and_party_model() -> None:
    """Validate official DIAN modulo-11 check digits across remainder 0, 1, and 11-r cases."""
    assert compute_dian_dv("999000001") == "2"
    assert compute_dian_dv("999000005") == "1"
    assert compute_dian_dv("999000012") == "3"
    assert compute_dian_dv("999000017") == "1"  # remainder == 1 branch
    assert compute_dian_dv("999000009") == "0"  # remainder == 0 branch

    valid_party = PartyModel(nit=" 999000005 ", dv="1", legal_name=" EMPRESA SINTETICA S.A.S. ")
    assert valid_party.nit == "999000005"
    assert valid_party.dv == "1"

    with pytest.raises(ValidationError, match="Invalid DIAN check digit"):
        PartyModel(nit="999000005", dv="9", legal_name="EMPRESA SINTETICA S.A.S.")

    for bad_nit in ("12345", "1" * 16, "9990000AA"):
        with pytest.raises(ValueError, match="6 to 15 numeric digits"):
            compute_dian_dv(bad_nit)


def test_parse_sample_xml_files_exact_accounting_and_batch_roundtrip(
    sample_xml_dir: Path,
    deterministic_batch: tuple[GenerationSummary, Path],
) -> None:
    """Verify exact Decimal reconciliation on reference samples and batch quarantine."""
    cop_doc = parse_ubl_xml_file(sample_xml_dir / "invoice_cop_standard.xml")
    assert cop_doc.document_type == "INVOICE"
    assert cop_doc.type_code == "01"
    assert cop_doc.document_id == "SETT2025000001"
    assert cop_doc.currency_code == "COP"
    assert cop_doc.line_extension_amount == Decimal("6659990.00")
    assert cop_doc.tax_exclusive_amount == Decimal("6659990.00")
    assert cop_doc.total_iva_amount == Decimal("1143559.50")
    assert cop_doc.tax_inclusive_amount == Decimal("7803549.50")
    assert cop_doc.payable_amount == Decimal("7803549.50")
    assert cop_doc.total_withholding_amount == Decimal("968468.33")
    wht_by_code = {w.tax_scheme_code: w for w in cop_doc.withholdings}
    assert wht_by_code["06"].taxable_amount == Decimal("6659990.00")
    assert wht_by_code["05"].taxable_amount == Decimal("1143559.50")
    assert wht_by_code["07"].taxable_amount == Decimal("6659990.00")

    usd_doc = parse_ubl_xml_file(sample_xml_dir / "invoice_usd_holiday.xml")
    assert usd_doc.currency_code == "USD"
    assert usd_doc.issue_date == date(2025, 7, 20)
    assert usd_doc.issue_time == time(14, 6, 0)
    assert usd_doc.issue_time.tzinfo is None
    assert usd_doc.payable_amount == Decimal("4689.08")

    cn_doc = parse_ubl_xml_file(sample_xml_dir / "credit_note_partial.xml")
    assert cn_doc.document_type == "CREDIT_NOTE"
    assert cn_doc.type_code == "91"
    assert cn_doc.referenced_document_id == "SETT2025000001"
    assert cn_doc.referenced_document_uuid == cop_doc.document_uuid
    assert cn_doc.payable_amount == Decimal("3512880.00")

    summary, batch_dir = deterministic_batch
    valid_parsed = [
        parse_ubl_xml_file(p)
        for p in sorted(batch_dir.glob("*.xml"))
        if not p.name.startswith("malformed_")
    ]
    assert len(valid_parsed) == summary.total_valid_documents

    with pytest.raises(XmlParseError):
        parse_ubl_xml_file(batch_dir / "malformed_01_truncated.xml")
    with pytest.raises(UblValidationError):
        parse_ubl_xml_file(batch_dir / "malformed_02_invalid_namespace.xml")
    with pytest.raises(UblValidationError):
        parse_ubl_xml_file(batch_dir / "malformed_03_missing_monetary_total.xml")


def test_ubl_document_rejects_invalid_withholding_bases_m03(
    sample_cop_invoice_bytes: bytes,
) -> None:
    """Verify M-03: ReteIVA ('05') cannot exceed IVA and '06'/'07' cannot exceed subtotal."""
    base_doc = parse_ubl_xml_bytes(sample_cop_invoice_bytes, source_name="cop.xml")

    # 1. Single ReteIVA ('05') erroneously computed over subtotal (6,659,990.00 > 1,143,559.50)
    bad_reteiva_xml = (
        sample_cop_invoice_bytes.decode("utf-8")
        .replace(
            '<cbc:TaxAmount currencyID="COP">171533.93</cbc:TaxAmount>\n'
            "    <cac:TaxSubtotal>\n"
            '      <cbc:TaxableAmount currencyID="COP">1143559.50</cbc:TaxableAmount>\n'
            '      <cbc:TaxAmount currencyID="COP">171533.93</cbc:TaxAmount>',
            '<cbc:TaxAmount currencyID="COP">998998.50</cbc:TaxAmount>\n'
            "    <cac:TaxSubtotal>\n"
            '      <cbc:TaxableAmount currencyID="COP">6659990.00</cbc:TaxableAmount>\n'
            '      <cbc:TaxAmount currencyID="COP">998998.50</cbc:TaxAmount>',
            1,
        )
        .encode("utf-8")
    )
    with pytest.raises(UblValidationError, match="ReteIVA"):
        parse_ubl_xml_bytes(bad_reteiva_xml, source_name="bad_reteiva_subtotal.xml")

    # 2. Accumulated ReteIVA ('05') bases exceeding total_iva_amount
    split_reteiva = [
        WithholdingTaxModel(
            tax_scheme_code="05",
            tax_scheme_name="ReteIVA",
            tax_percent=Decimal("15.000000"),
            taxable_amount=Decimal("700000.00"),
            tax_amount=Decimal("105000.00"),
        ),
        WithholdingTaxModel(
            tax_scheme_code="05",
            tax_scheme_name="ReteIVA",
            tax_percent=Decimal("15.000000"),
            taxable_amount=Decimal("700000.00"),
            tax_amount=Decimal("105000.00"),
        ),
    ]
    base_payload = base_doc.model_dump()
    base_payload["withholdings"] = split_reteiva
    base_payload["total_withholding_amount"] = Decimal("210000.00")
    with pytest.raises(ValidationError, match="Sum of ReteIVA"):
        UblDocumentModel(**base_payload)

    # 3. ReteIVA ('05') with positive base on a 0% IVA invoice
    zero_iva_doc = UblDocumentModel(
        document_type="INVOICE",
        type_code="01",
        document_id="SETT2025888888",
        document_uuid=base_doc.document_uuid,
        issue_date=date(2025, 2, 12),
        issue_time=time(12, 0, 0),
        currency_code="COP",
        supplier=base_doc.supplier,
        customer=base_doc.customer,
        lines=[
            InvoiceLineModel(
                line_id="1",
                item_code="AGR-INS-002",
                item_description="INSUMO EXENTO",
                quantity=Decimal("1.0000"),
                unit_price=Decimal("1000.0000"),
                line_extension_amount=Decimal("1000.00"),
                tax_percent=Decimal("0.000000"),
                tax_amount=Decimal("0.00"),
            )
        ],
        tax_subtotals=[
            TaxSubtotalModel(
                tax_percent=Decimal("0.000000"),
                taxable_amount=Decimal("1000.00"),
                tax_amount=Decimal("0.00"),
            )
        ],
        line_extension_amount=Decimal("1000.00"),
        tax_exclusive_amount=Decimal("1000.00"),
        tax_inclusive_amount=Decimal("1000.00"),
        payable_amount=Decimal("1000.00"),
        total_iva_amount=Decimal("0.00"),
    )
    zero_iva_payload = zero_iva_doc.model_dump()
    zero_iva_payload["withholdings"] = [
        WithholdingTaxModel(
            tax_scheme_code="05",
            tax_scheme_name="ReteIVA",
            tax_percent=Decimal("15.000000"),
            taxable_amount=Decimal("100.00"),
            tax_amount=Decimal("15.00"),
        )
    ]
    zero_iva_payload["total_withholding_amount"] = Decimal("15.00")
    with pytest.raises(ValidationError, match="ReteIVA"):
        UblDocumentModel(**zero_iva_payload)

    # 4. ReteFuente ('06') and ReteICA ('07') exceeding tax_exclusive_amount
    for scheme_code, scheme_name, rate, tax_val in (
        ("06", "ReteFuente", Decimal("10.000000"), Decimal("780354.95")),
        ("07", "ReteICA", Decimal("1.000000"), Decimal("78035.50")),
    ):
        over_base_payload = base_doc.model_dump()
        over_base_payload["withholdings"] = [
            WithholdingTaxModel(
                tax_scheme_code=scheme_code,  # type: ignore[arg-type]
                tax_scheme_name=scheme_name,
                tax_percent=rate,
                taxable_amount=base_doc.tax_inclusive_amount,
                tax_amount=tax_val,
            )
        ]
        over_base_payload["total_withholding_amount"] = tax_val
        with pytest.raises(ValidationError, match="cannot exceed header tax_exclusive_amount"):
            UblDocumentModel(**over_base_payload)


def test_parser_rejects_structural_and_reconciliation_corruptions(
    sample_cop_invoice_bytes: bytes,
    sample_credit_note_bytes: bytes,
) -> None:
    """Verify UblValidationError on corrupted namespaces, totals, currencies, and references."""
    cop_text = sample_cop_invoice_bytes.decode("utf-8")
    cn_text = sample_credit_note_bytes.decode("utf-8")

    corrupted_cases: list[tuple[str, bytes]] = [
        (
            "invalid_ns",
            build_malformed_xml_bytes(sample_cop_invoice_bytes, MalformedKind.INVALID_NAMESPACE),
        ),
        (
            "missing_monetary",
            build_malformed_xml_bytes(
                sample_cop_invoice_bytes, MalformedKind.MISSING_MONETARY_TOTAL
            ),
        ),
        (
            "payable_subtracting_withholdings",
            cop_text.replace(
                '<cbc:PayableAmount currencyID="COP">7803549.50</cbc:PayableAmount>',
                '<cbc:PayableAmount currencyID="COP">6835081.17</cbc:PayableAmount>',
                1,
            ).encode("utf-8"),
        ),
        (
            "currency_mismatch",
            cop_text.replace(
                '<cbc:PayableAmount currencyID="COP">7803549.50</cbc:PayableAmount>',
                '<cbc:PayableAmount currencyID="USD">7803549.50</cbc:PayableAmount>',
                1,
            ).encode("utf-8"),
        ),
        (
            "charge_indicator_true",
            cop_text.replace(
                "<cbc:ChargeIndicator>false</cbc:ChargeIndicator>",
                "<cbc:ChargeIndicator>true</cbc:ChargeIndicator>",
                1,
            ).encode("utf-8"),
        ),
        (
            "invalid_issue_date",
            cop_text.replace(
                "<cbc:IssueDate>2025-02-12</cbc:IssueDate>",
                "<cbc:IssueDate>2025-02-30</cbc:IssueDate>",
                1,
            ).encode("utf-8"),
        ),
        (
            "invalid_issue_time",
            cop_text.replace(
                "<cbc:IssueTime>18:53:00-05:00</cbc:IssueTime>",
                "<cbc:IssueTime>25:99:00-05:00</cbc:IssueTime>",
                1,
            ).encode("utf-8"),
        ),
        (
            "duplicate_line_id",
            cop_text.replace("<cbc:ID>2</cbc:ID>", "<cbc:ID>1</cbc:ID>", 1).encode("utf-8"),
        ),
        (
            "credit_note_missing_billing_ref",
            cn_text.replace(
                "  <cac:BillingReference>\n"
                "    <cac:InvoiceDocumentReference>\n"
                "      <cbc:ID>SETT2025000001</cbc:ID>\n"
                '      <cbc:UUID schemeName="CUFE-SHA384">'
                "d56a4bc488fe75cef3376de03b79e4db61d89390f763bee7a274c9f8111ba65f720fd558074d210f78f76bb8d3795cf9"
                "</cbc:UUID>\n"
                "    </cac:InvoiceDocumentReference>\n"
                "  </cac:BillingReference>\n",
                "",
                1,
            ).encode("utf-8"),
        ),
    ]

    for case_name, payload in corrupted_cases:
        with pytest.raises(UblValidationError):
            parse_ubl_xml_bytes(payload, source_name=case_name)
