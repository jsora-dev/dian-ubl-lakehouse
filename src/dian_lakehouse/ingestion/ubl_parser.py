"""Secure DIAN UBL 2.1 XML parser powered exclusively by defusedxml."""

from datetime import date, time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from defusedxml import ElementTree as DefusedET
from defusedxml.common import DefusedXmlException
from pydantic import ValidationError

from dian_lakehouse.ingestion.models import (
    InvoiceLineModel,
    PartyModel,
    TaxSubtotalModel,
    UblDocumentModel,
    WithholdingTaxModel,
    round_currency,
)

UBL_INVOICE_NS = "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
UBL_CREDIT_NOTE_NS = "urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2"
UBL_CAC_NS = "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
UBL_CBC_NS = "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"

INVOICE_ROOT_TAG = f"{{{UBL_INVOICE_NS}}}Invoice"
CREDIT_NOTE_ROOT_TAG = f"{{{UBL_CREDIT_NOTE_NS}}}CreditNote"


class UblIngestionError(Exception):
    """Base domain error for UBL 2.1 XML parsing and contract validation."""


class XmlParseError(UblIngestionError):
    """Raised when XML bytes are unreadable, syntactically malformed, or unsafe (XXE/DTD)."""


class UblValidationError(UblIngestionError):
    """Raised when a well-formed XML fails UBL 2.1 structure or Pydantic fiscal rules."""


def _cac(local_name: str) -> str:
    return f"{{{UBL_CAC_NS}}}{local_name}"


def _cbc(local_name: str) -> str:
    return f"{{{UBL_CBC_NS}}}{local_name}"


def _require_element(parent: Any, qualified_tag: str, context: str, source_name: str) -> Any:
    element = parent.find(qualified_tag)
    if element is None:
        raise UblValidationError(
            f"Missing required XML element '{qualified_tag}' in {context} ({source_name})."
        )
    return element


def _require_text(parent: Any, qualified_tag: str, context: str, source_name: str) -> str:
    element = _require_element(parent, qualified_tag, context, source_name)
    text = (element.text or "").strip()
    if not text:
        raise UblValidationError(
            f"Empty text in required XML element '{qualified_tag}' in {context} ({source_name})."
        )
    return text


def _optional_text(parent: Any, qualified_tag: str) -> str | None:
    element = parent.find(qualified_tag)
    if element is None or element.text is None:
        return None
    stripped = element.text.strip()
    return stripped or None


def _require_monetary_text(
    parent: Any,
    qualified_tag: str,
    expected_currency: str,
    context: str,
    source_name: str,
) -> str:
    element = _require_element(parent, qualified_tag, context, source_name)
    currency_attr = element.attrib.get("currencyID", "").strip()
    if currency_attr != expected_currency:
        raise UblValidationError(
            f"Currency mismatch on '{qualified_tag}' in {context} ({source_name}): "
            f"expected '{expected_currency}', got '{currency_attr or '<missing>'}'."
        )
    text = (element.text or "").strip()
    if not text:
        raise UblValidationError(
            f"Empty monetary amount on '{qualified_tag}' in {context} ({source_name})."
        )
    return text


def _optional_monetary_text(
    parent: Any,
    qualified_tag: str,
    expected_currency: str,
    context: str,
    source_name: str,
    default: str = "0.00",
) -> str:
    element = parent.find(qualified_tag)
    if element is None:
        return default
    currency_attr = element.attrib.get("currencyID", "").strip()
    if currency_attr != expected_currency:
        raise UblValidationError(
            f"Currency mismatch on '{qualified_tag}' in {context} ({source_name}): "
            f"expected '{expected_currency}', got '{currency_attr or '<missing>'}'."
        )
    text = (element.text or "").strip()
    if not text:
        raise UblValidationError(
            f"Empty monetary amount on '{qualified_tag}' in {context} ({source_name})."
        )
    return text


def _parse_decimal_str(raw_value: str, field_label: str, source_name: str) -> Decimal:
    try:
        parsed = Decimal(raw_value)
    except InvalidOperation as exc:
        raise UblValidationError(
            f"Invalid numeric literal '{raw_value}' in {field_label} ({source_name})."
        ) from exc
    if not parsed.is_finite():
        raise UblValidationError(
            f"Non-finite numeric literal '{raw_value}' in {field_label} ({source_name})."
        )
    return parsed


def _parse_party(party_wrapper: Any, role_label: str, source_name: str) -> PartyModel:
    party_el = _require_element(party_wrapper, _cac("Party"), role_label, source_name)
    tax_scheme_el = _require_element(
        party_el, _cac("PartyTaxScheme"), f"{role_label}/Party", source_name
    )
    legal_name = _require_text(
        tax_scheme_el, _cbc("RegistrationName"), f"{role_label}/PartyTaxScheme", source_name
    )
    company_id_el = _require_element(
        tax_scheme_el, _cbc("CompanyID"), f"{role_label}/PartyTaxScheme", source_name
    )
    nit = (company_id_el.text or "").strip()
    dv = company_id_el.attrib.get("schemeID", "").strip()
    if not nit or not dv:
        raise UblValidationError(
            f"Missing NIT or schemeID check digit in {role_label} ({source_name})."
        )
    tax_regime_code = _optional_text(tax_scheme_el, _cbc("TaxLevelCode")) or "48"
    return PartyModel(
        nit=nit,
        dv=dv,
        legal_name=legal_name,
        tax_regime_code=tax_regime_code,
    )


def _parse_tax_totals(
    root: Any,
    currency_code: str,
    source_name: str,
) -> tuple[Decimal, list[TaxSubtotalModel]]:
    tax_total_elements = root.findall(_cac("TaxTotal"))
    if not tax_total_elements:
        raise UblValidationError(f"Missing root cac:TaxTotal block ({source_name}).")

    total_iva = Decimal("0.00")
    subtotals: list[TaxSubtotalModel] = []

    for idx, tax_total_el in enumerate(tax_total_elements, start=1):
        ctx = f"TaxTotal[{idx}]"
        block_tax_raw = _require_monetary_text(
            tax_total_el, _cbc("TaxAmount"), currency_code, ctx, source_name
        )
        block_tax = round_currency(
            _parse_decimal_str(block_tax_raw, f"{ctx}/TaxAmount", source_name)
        )
        subtotal_els = tax_total_el.findall(_cac("TaxSubtotal"))
        if not subtotal_els:
            raise UblValidationError(f"Missing cac:TaxSubtotal inside {ctx} ({source_name}).")

        sum_block_subtotals = Decimal("0.00")
        for sub_idx, sub_el in enumerate(subtotal_els, start=1):
            sub_ctx = f"{ctx}/TaxSubtotal[{sub_idx}]"
            taxable_raw = _require_monetary_text(
                sub_el, _cbc("TaxableAmount"), currency_code, sub_ctx, source_name
            )
            tax_raw = _require_monetary_text(
                sub_el, _cbc("TaxAmount"), currency_code, sub_ctx, source_name
            )
            category_el = _require_element(sub_el, _cac("TaxCategory"), sub_ctx, source_name)
            percent_raw = _require_text(
                category_el, _cbc("Percent"), f"{sub_ctx}/TaxCategory", source_name
            )
            scheme_el = _require_element(
                category_el, _cac("TaxScheme"), f"{sub_ctx}/TaxCategory", source_name
            )
            scheme_id = _require_text(scheme_el, _cbc("ID"), f"{sub_ctx}/TaxScheme", source_name)
            scheme_name = _require_text(
                scheme_el, _cbc("Name"), f"{sub_ctx}/TaxScheme", source_name
            )
            sub_model = TaxSubtotalModel(
                tax_scheme_code=scheme_id,  # type: ignore[arg-type]
                tax_scheme_name=scheme_name,
                tax_percent=percent_raw,  # type: ignore[arg-type]
                taxable_amount=taxable_raw,  # type: ignore[arg-type]
                tax_amount=tax_raw,  # type: ignore[arg-type]
            )
            sum_block_subtotals += sub_model.tax_amount
            subtotals.append(sub_model)

        if block_tax != sum_block_subtotals:
            raise UblValidationError(
                f"{ctx} TaxAmount ({block_tax}) does not match subtotal sum "
                f"({sum_block_subtotals}) in {source_name}."
            )
        total_iva += block_tax

    return total_iva, subtotals


def _parse_withholdings(
    root: Any,
    currency_code: str,
    source_name: str,
) -> tuple[Decimal, list[WithholdingTaxModel]]:
    withholding_elements = root.findall(_cac("WithholdingTaxTotal"))
    total_withholding = Decimal("0.00")
    withholdings: list[WithholdingTaxModel] = []

    for idx, wht_el in enumerate(withholding_elements, start=1):
        ctx = f"WithholdingTaxTotal[{idx}]"
        block_tax_raw = _require_monetary_text(
            wht_el, _cbc("TaxAmount"), currency_code, ctx, source_name
        )
        block_tax = round_currency(
            _parse_decimal_str(block_tax_raw, f"{ctx}/TaxAmount", source_name)
        )
        subtotal_els = wht_el.findall(_cac("TaxSubtotal"))
        if not subtotal_els:
            raise UblValidationError(f"Missing cac:TaxSubtotal inside {ctx} ({source_name}).")

        sum_subtotals = Decimal("0.00")
        for sub_idx, sub_el in enumerate(subtotal_els, start=1):
            sub_ctx = f"{ctx}/TaxSubtotal[{sub_idx}]"
            taxable_raw = _require_monetary_text(
                sub_el, _cbc("TaxableAmount"), currency_code, sub_ctx, source_name
            )
            tax_raw = _require_monetary_text(
                sub_el, _cbc("TaxAmount"), currency_code, sub_ctx, source_name
            )
            category_el = _require_element(sub_el, _cac("TaxCategory"), sub_ctx, source_name)
            percent_raw = _require_text(
                category_el, _cbc("Percent"), f"{sub_ctx}/TaxCategory", source_name
            )
            scheme_el = _require_element(
                category_el, _cac("TaxScheme"), f"{sub_ctx}/TaxCategory", source_name
            )
            scheme_id = _require_text(scheme_el, _cbc("ID"), f"{sub_ctx}/TaxScheme", source_name)
            scheme_name = _require_text(
                scheme_el, _cbc("Name"), f"{sub_ctx}/TaxScheme", source_name
            )
            wht_model = WithholdingTaxModel(
                tax_scheme_code=scheme_id,  # type: ignore[arg-type]
                tax_scheme_name=scheme_name,
                tax_percent=percent_raw,  # type: ignore[arg-type]
                taxable_amount=taxable_raw,  # type: ignore[arg-type]
                tax_amount=tax_raw,  # type: ignore[arg-type]
            )
            sum_subtotals += wht_model.tax_amount
            withholdings.append(wht_model)

        if block_tax != sum_subtotals:
            raise UblValidationError(
                f"{ctx} TaxAmount ({block_tax}) does not match withholding subtotals "
                f"({sum_subtotals}) in {source_name}."
            )
        total_withholding += block_tax

    return total_withholding, withholdings


def _parse_lines(
    root: Any,
    line_tag: str,
    quantity_tag: str,
    currency_code: str,
    source_name: str,
) -> list[InvoiceLineModel]:
    line_elements = root.findall(line_tag)
    if not line_elements:
        raise UblValidationError(
            f"Document must contain at least one '{line_tag}' element ({source_name})."
        )

    lines: list[InvoiceLineModel] = []
    for idx, line_el in enumerate(line_elements, start=1):
        ctx = f"Line[{idx}]"
        line_id = _require_text(line_el, _cbc("ID"), ctx, source_name)
        quantity_raw = _require_text(line_el, quantity_tag, ctx, source_name)
        line_ext_raw = _require_monetary_text(
            line_el, _cbc("LineExtensionAmount"), currency_code, ctx, source_name
        )

        allowance_sum = Decimal("0.00")
        for ac_idx, ac_el in enumerate(line_el.findall(_cac("AllowanceCharge")), start=1):
            ac_ctx = f"{ctx}/AllowanceCharge[{ac_idx}]"
            indicator = _require_text(ac_el, _cbc("ChargeIndicator"), ac_ctx, source_name).lower()
            if indicator != "false":
                raise UblValidationError(
                    f"Unsupported line ChargeIndicator '{indicator}' in {ac_ctx} ({source_name})."
                )
            amount_raw = _require_monetary_text(
                ac_el, _cbc("Amount"), currency_code, ac_ctx, source_name
            )
            allowance_sum += round_currency(
                _parse_decimal_str(amount_raw, f"{ac_ctx}/Amount", source_name)
            )

        tax_total_el = _require_element(line_el, _cac("TaxTotal"), ctx, source_name)
        line_tax_raw = _require_monetary_text(
            tax_total_el, _cbc("TaxAmount"), currency_code, f"{ctx}/TaxTotal", source_name
        )
        sub_el = _require_element(tax_total_el, _cac("TaxSubtotal"), f"{ctx}/TaxTotal", source_name)
        sub_taxable_raw = _require_monetary_text(
            sub_el, _cbc("TaxableAmount"), currency_code, f"{ctx}/TaxSubtotal", source_name
        )
        if _parse_decimal_str(
            sub_taxable_raw, f"{ctx}/TaxableAmount", source_name
        ) != _parse_decimal_str(line_ext_raw, f"{ctx}/LineExtensionAmount", source_name):
            raise UblValidationError(
                f"{ctx} TaxSubtotal/TaxableAmount ({sub_taxable_raw}) does not match "
                f"LineExtensionAmount ({line_ext_raw}) in {source_name}."
            )
        category_el = _require_element(
            sub_el, _cac("TaxCategory"), f"{ctx}/TaxSubtotal", source_name
        )
        percent_raw = _require_text(category_el, _cbc("Percent"), f"{ctx}/TaxCategory", source_name)
        scheme_el = _require_element(
            category_el, _cac("TaxScheme"), f"{ctx}/TaxCategory", source_name
        )
        scheme_id = _require_text(scheme_el, _cbc("ID"), f"{ctx}/TaxScheme", source_name)

        item_el = _require_element(line_el, _cac("Item"), ctx, source_name)
        description = _require_text(item_el, _cbc("Description"), f"{ctx}/Item", source_name)
        std_id_el = _require_element(
            item_el, _cac("StandardItemIdentification"), f"{ctx}/Item", source_name
        )
        item_code = _require_text(
            std_id_el, _cbc("ID"), f"{ctx}/StandardItemIdentification", source_name
        )

        price_el = _require_element(line_el, _cac("Price"), ctx, source_name)
        unit_price_raw = _require_monetary_text(
            price_el, _cbc("PriceAmount"), currency_code, f"{ctx}/Price", source_name
        )

        lines.append(
            InvoiceLineModel(
                line_id=line_id,
                item_code=item_code,
                item_description=description,
                quantity=quantity_raw,  # type: ignore[arg-type]
                unit_price=unit_price_raw,  # type: ignore[arg-type]
                line_allowance_amount=allowance_sum,
                line_extension_amount=line_ext_raw,  # type: ignore[arg-type]
                tax_scheme_code=scheme_id,  # type: ignore[arg-type]
                tax_percent=percent_raw,  # type: ignore[arg-type]
                tax_amount=line_tax_raw,  # type: ignore[arg-type]
            )
        )

    return lines


def parse_ubl_xml_bytes(xml_bytes: bytes, source_name: str = "<memory>") -> UblDocumentModel:
    """Safely parse raw UBL 2.1 XML bytes using defusedxml and validate against Pydantic."""
    if not xml_bytes or not xml_bytes.strip():
        raise XmlParseError(f"Empty XML payload in {source_name}.")

    try:
        root = DefusedET.fromstring(
            xml_bytes,
            forbid_dtd=True,
            forbid_entities=True,
            forbid_external=True,
        )
    except (DefusedXmlException, DefusedET.ParseError, UnicodeDecodeError, SyntaxError) as exc:
        raise XmlParseError(f"Failed to parse XML safely in {source_name}: {exc}") from exc

    if root.tag == INVOICE_ROOT_TAG:
        document_type = "INVOICE"
        type_code = _require_text(root, _cbc("InvoiceTypeCode"), "Invoice", source_name)
        referenced_doc_id: str | None = None
        referenced_doc_uuid: str | None = None
        line_tag = _cac("InvoiceLine")
        quantity_tag = _cbc("InvoicedQuantity")
    elif root.tag == CREDIT_NOTE_ROOT_TAG:
        document_type = "CREDIT_NOTE"
        type_code = _require_text(root, _cbc("CreditNoteTypeCode"), "CreditNote", source_name)
        billing_ref_el = _require_element(root, _cac("BillingReference"), "CreditNote", source_name)
        inv_ref_el = _require_element(
            billing_ref_el,
            _cac("InvoiceDocumentReference"),
            "CreditNote/BillingReference",
            source_name,
        )
        referenced_doc_id = _require_text(
            inv_ref_el, _cbc("ID"), "InvoiceDocumentReference", source_name
        )
        referenced_doc_uuid = _require_text(
            inv_ref_el, _cbc("UUID"), "InvoiceDocumentReference", source_name
        )
        line_tag = _cac("CreditNoteLine")
        quantity_tag = _cbc("CreditedQuantity")
    else:
        raise UblValidationError(
            f"Unsupported root element '{root.tag}' in {source_name}; "
            "expected UBL 2.1 Invoice or CreditNote."
        )

    try:
        document_id = _require_text(root, _cbc("ID"), "Header", source_name)
        document_uuid = _require_text(root, _cbc("UUID"), "Header", source_name)
        issue_date_str = _require_text(root, _cbc("IssueDate"), "Header", source_name)
        issue_time_str = _require_text(root, _cbc("IssueTime"), "Header", source_name)
        currency_code = _require_text(root, _cbc("DocumentCurrencyCode"), "Header", source_name)

        try:
            parsed_issue_date = date.fromisoformat(issue_date_str)
        except ValueError as exc:
            raise UblValidationError(
                f"Invalid IssueDate '{issue_date_str}' in {source_name}."
            ) from exc

        try:
            parsed_issue_time = time.fromisoformat(issue_time_str)
        except ValueError as exc:
            raise UblValidationError(
                f"Invalid IssueTime '{issue_time_str}' in {source_name}."
            ) from exc

        supplier_wrapper = _require_element(
            root, _cac("AccountingSupplierParty"), "Header", source_name
        )
        customer_wrapper = _require_element(
            root, _cac("AccountingCustomerParty"), "Header", source_name
        )
        supplier = _parse_party(supplier_wrapper, "AccountingSupplierParty", source_name)
        customer = _parse_party(customer_wrapper, "AccountingCustomerParty", source_name)

        total_iva_amount, tax_subtotals = _parse_tax_totals(root, currency_code, source_name)
        total_withholding_amount, withholdings = _parse_withholdings(
            root, currency_code, source_name
        )

        monetary_el = _require_element(root, _cac("LegalMonetaryTotal"), "Header", source_name)
        line_ext_raw = _require_monetary_text(
            monetary_el,
            _cbc("LineExtensionAmount"),
            currency_code,
            "LegalMonetaryTotal",
            source_name,
        )
        tax_excl_raw = _require_monetary_text(
            monetary_el,
            _cbc("TaxExclusiveAmount"),
            currency_code,
            "LegalMonetaryTotal",
            source_name,
        )
        tax_incl_raw = _require_monetary_text(
            monetary_el,
            _cbc("TaxInclusiveAmount"),
            currency_code,
            "LegalMonetaryTotal",
            source_name,
        )
        allowance_total_raw = _optional_monetary_text(
            monetary_el,
            _cbc("AllowanceTotalAmount"),
            currency_code,
            "LegalMonetaryTotal",
            source_name,
            default="0.00",
        )
        payable_raw = _require_monetary_text(
            monetary_el,
            _cbc("PayableAmount"),
            currency_code,
            "LegalMonetaryTotal",
            source_name,
        )

        lines = _parse_lines(root, line_tag, quantity_tag, currency_code, source_name)

        return UblDocumentModel(
            document_type=document_type,  # type: ignore[arg-type]
            type_code=type_code,  # type: ignore[arg-type]
            document_id=document_id,
            document_uuid=document_uuid,
            issue_date=parsed_issue_date,
            issue_time=parsed_issue_time,
            currency_code=currency_code,  # type: ignore[arg-type]
            referenced_document_id=referenced_doc_id,
            referenced_document_uuid=referenced_doc_uuid,
            supplier=supplier,
            customer=customer,
            lines=lines,
            tax_subtotals=tax_subtotals,
            withholdings=withholdings,
            line_extension_amount=line_ext_raw,  # type: ignore[arg-type]
            tax_exclusive_amount=tax_excl_raw,  # type: ignore[arg-type]
            tax_inclusive_amount=tax_incl_raw,  # type: ignore[arg-type]
            allowance_total_amount=allowance_total_raw,  # type: ignore[arg-type]
            payable_amount=payable_raw,  # type: ignore[arg-type]
            total_iva_amount=total_iva_amount,
            total_withholding_amount=total_withholding_amount,
        )
    except ValidationError as exc:
        raise UblValidationError(
            f"Contract validation failed for UBL document in {source_name}: {exc}"
        ) from exc


def parse_ubl_xml_file(path: Path) -> UblDocumentModel:
    """Read an XML file from disk and parse it securely into UblDocumentModel."""
    try:
        raw_bytes = path.read_bytes()
    except OSError as exc:
        raise XmlParseError(f"Unable to read XML file '{path}': {exc}") from exc
    return parse_ubl_xml_bytes(raw_bytes, source_name=path.name)
