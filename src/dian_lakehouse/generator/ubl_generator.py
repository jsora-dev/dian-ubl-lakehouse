"""Deterministic DIAN UBL 2.1 XML generator for synthetic Invoices and CreditNotes."""

import hashlib
import random
from dataclasses import dataclass, field
from datetime import date, time, timedelta
from decimal import Decimal
from pathlib import Path

from dian_lakehouse.generator.catalog import (
    COLOMBIAN_HOLIDAYS_2025,
    ITEMS_IVA_0,
    ITEMS_IVA_5,
    ITEMS_IVA_19,
    SYNTHETIC_CUSTOMERS,
    SYNTHETIC_ITEMS,
    SYNTHETIC_SUPPLIERS,
    WITHHOLDING_RETEFUENTE_OPTIONS,
    WITHHOLDING_RETEICA_OPTIONS,
    WITHHOLDING_RETEIVA_15,
    SyntheticItemSpec,
    SyntheticPartySpec,
)
from dian_lakehouse.generator.scenarios import (
    MANDATORY_EDGE_INVOICES_2025,
    ODD_ROUNDING_QUANTITIES,
    MalformedKind,
    MandatoryInvoiceSeedSpec,
    build_malformed_xml_bytes,
)
from dian_lakehouse.ingestion.models import (
    HUNDRED,
    CurrencyCode,
    InvoiceLineModel,
    PartyModel,
    TaxSubtotalModel,
    UblDocumentModel,
    WithholdingTaxModel,
    round_currency,
)
from dian_lakehouse.ingestion.ubl_parser import (
    UBL_CAC_NS,
    UBL_CBC_NS,
    UBL_CREDIT_NOTE_NS,
    UBL_INVOICE_NS,
)


@dataclass(frozen=True, slots=True)
class GenerationSummary:
    """Immutable summary of a synthetic UBL 2.1 XML generation run."""

    output_dir: Path
    seed: int
    total_valid_documents: int
    invoices_count: int
    credit_notes_count: int
    malformed_count: int


@dataclass(slots=True)
class _XmlNode:
    """Lightweight deterministic XML node serializer avoiding global namespace state."""

    tag: str
    text: str | None = None
    attrib: dict[str, str] = field(default_factory=dict)
    children: list["_XmlNode"] = field(default_factory=list)

    def add(
        self,
        tag: str,
        text: str | None = None,
        **attrib: str,
    ) -> "_XmlNode":
        child = _XmlNode(tag=tag, text=text, attrib=dict(attrib))
        self.children.append(child)
        return child

    def render(self, indent_level: int = 0) -> str:
        pad = "  " * indent_level
        attr_str = "".join(f' {key}="{_escape_xml(val)}"' for key, val in self.attrib.items())
        if not self.children and self.text is None:
            return f"{pad}<{self.tag}{attr_str}/>"
        if not self.children:
            return f"{pad}<{self.tag}{attr_str}>{_escape_xml(self.text or '')}</{self.tag}>"
        inner_lines = [child.render(indent_level + 1) for child in self.children]
        joined = "\n".join(inner_lines)
        return f"{pad}<{self.tag}{attr_str}>\n{joined}\n{pad}</{self.tag}>"


def _escape_xml(raw: str) -> str:
    return (
        raw.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def _fmt_money(amount: Decimal) -> str:
    return f"{amount:.2f}"


def _fmt_qty(amount: Decimal) -> str:
    return f"{amount:.4f}"


def _fmt_rate(rate: Decimal) -> str:
    normalized = f"{rate:.6f}".rstrip("0").rstrip(".")
    if "." not in normalized:
        return f"{normalized}.00"
    decimals = normalized.split(".")[1]
    if len(decimals) < 2:
        return f"{normalized}{'0' * (2 - len(decimals))}"
    return normalized


def compute_synthetic_cufe(
    *,
    document_type: str,
    document_id: str,
    issue_date: date,
    issue_time: time,
    supplier_nit: str,
    customer_nit: str,
    line_extension_amount: Decimal,
    total_iva_amount: Decimal,
    payable_amount: Decimal,
    currency_code: str,
    seed: int,
) -> str:
    """Compute a deterministic 96-hex-character synthetic SHA-384 CUFE/CUDE."""
    canonical = (
        f"SYNTHETIC-DIAN-UBL21|{seed}|{document_type}|{document_id}|"
        f"{issue_date.isoformat()}|{issue_time.isoformat()}|"
        f"{supplier_nit}|{customer_nit}|{_fmt_money(line_extension_amount)}|"
        f"{_fmt_money(total_iva_amount)}|{_fmt_money(payable_amount)}|{currency_code}"
    )
    return hashlib.sha384(canonical.encode("utf-8")).hexdigest()


def _party_to_model(spec: SyntheticPartySpec) -> PartyModel:
    return PartyModel(
        nit=spec.nit,
        dv=spec.dv,
        legal_name=spec.legal_name,
        tax_regime_code=spec.tax_regime_code,
    )


def _clamp_date(candidate: date, start_date: date, end_date: date) -> date:
    if candidate < start_date:
        return start_date
    if candidate > end_date:
        return end_date
    return candidate


def _build_line_model(
    *,
    line_number: int,
    item: SyntheticItemSpec,
    currency_code: CurrencyCode,
    quantity: Decimal,
    discount_ratio: Decimal,
) -> InvoiceLineModel:
    unit_price = item.cop_unit_price if currency_code == "COP" else item.usd_unit_price
    gross_amount = round_currency(quantity * unit_price)
    if discount_ratio >= Decimal("1.00"):
        allowance = gross_amount
    elif discount_ratio <= Decimal("0.00"):
        allowance = Decimal("0.00")
    else:
        allowance = round_currency(gross_amount * discount_ratio)

    extension = gross_amount - allowance
    iva_amount = round_currency(extension * item.iva_percent / HUNDRED)

    return InvoiceLineModel(
        line_id=str(line_number),
        item_code=item.item_code,
        item_description=item.description,
        quantity=quantity,
        unit_price=unit_price,
        line_allowance_amount=allowance,
        line_extension_amount=extension,
        tax_scheme_code="01",
        tax_percent=item.iva_percent,
        tax_amount=iva_amount,
    )


def _aggregate_iva_subtotals(lines: list[InvoiceLineModel]) -> list[TaxSubtotalModel]:
    grouped: dict[Decimal, tuple[Decimal, Decimal]] = {}
    for line in lines:
        base_acc, tax_acc = grouped.get(line.tax_percent, (Decimal("0.00"), Decimal("0.00")))
        grouped[line.tax_percent] = (
            base_acc + line.line_extension_amount,
            tax_acc + line.tax_amount,
        )

    return [
        TaxSubtotalModel(
            tax_scheme_code="01",
            tax_scheme_name="IVA",
            tax_percent=rate,
            taxable_amount=totals[0],
            tax_amount=totals[1],
        )
        for rate, totals in sorted(grouped.items(), key=lambda pair: pair[0])
    ]


def _build_withholdings(
    *,
    rng: random.Random,
    line_extension_amount: Decimal,
    total_iva_amount: Decimal,
    include_all_three: bool,
) -> list[WithholdingTaxModel]:
    if line_extension_amount <= Decimal("0.00"):
        return []

    withholdings: list[WithholdingTaxModel] = []
    retefuente_rule = rng.choice(WITHHOLDING_RETEFUENTE_OPTIONS)
    rf_tax = round_currency(line_extension_amount * retefuente_rule.percent / HUNDRED)
    withholdings.append(
        WithholdingTaxModel(
            tax_scheme_code="06",
            tax_scheme_name=retefuente_rule.scheme_name,
            tax_percent=retefuente_rule.percent,
            taxable_amount=line_extension_amount,
            tax_amount=rf_tax,
        )
    )

    if (include_all_three or rng.random() < 0.55) and total_iva_amount > Decimal("0.00"):
        riva_tax = round_currency(total_iva_amount * WITHHOLDING_RETEIVA_15.percent / HUNDRED)
        if riva_tax > Decimal("0.00"):
            withholdings.append(
                WithholdingTaxModel(
                    tax_scheme_code="05",
                    tax_scheme_name=WITHHOLDING_RETEIVA_15.scheme_name,
                    tax_percent=WITHHOLDING_RETEIVA_15.percent,
                    taxable_amount=total_iva_amount,
                    tax_amount=riva_tax,
                )
            )

    if include_all_three or rng.random() < 0.65:
        reteica_rule = rng.choice(WITHHOLDING_RETEICA_OPTIONS)
        rica_tax = round_currency(line_extension_amount * reteica_rule.percent / HUNDRED)
        if rica_tax > Decimal("0.00"):
            withholdings.append(
                WithholdingTaxModel(
                    tax_scheme_code="07",
                    tax_scheme_name=reteica_rule.scheme_name,
                    tax_percent=reteica_rule.percent,
                    taxable_amount=line_extension_amount,
                    tax_amount=rica_tax,
                )
            )

    return withholdings


def _assemble_document(
    *,
    document_type: str,
    document_id: str,
    issue_date: date,
    issue_time: time,
    currency_code: CurrencyCode,
    supplier: PartyModel,
    customer: PartyModel,
    lines: list[InvoiceLineModel],
    withholdings: list[WithholdingTaxModel],
    seed: int,
    referenced_document_id: str | None = None,
    referenced_document_uuid: str | None = None,
) -> UblDocumentModel:
    tax_subtotals = _aggregate_iva_subtotals(lines)
    line_extension_amount = sum((line.line_extension_amount for line in lines), Decimal("0.00"))
    total_iva_amount = sum((line.tax_amount for line in lines), Decimal("0.00"))
    tax_exclusive_amount = line_extension_amount
    tax_inclusive_amount = line_extension_amount + total_iva_amount
    allowance_total_amount = Decimal("0.00")
    payable_amount = tax_inclusive_amount - allowance_total_amount
    total_withholding_amount = sum((w.tax_amount for w in withholdings), Decimal("0.00"))

    doc_uuid = compute_synthetic_cufe(
        document_type=document_type,
        document_id=document_id,
        issue_date=issue_date,
        issue_time=issue_time,
        supplier_nit=supplier.nit,
        customer_nit=customer.nit,
        line_extension_amount=line_extension_amount,
        total_iva_amount=total_iva_amount,
        payable_amount=payable_amount,
        currency_code=currency_code,
        seed=seed,
    )

    type_code = "01" if document_type == "INVOICE" else "91"
    return UblDocumentModel(
        document_type=document_type,  # type: ignore[arg-type]
        type_code=type_code,  # type: ignore[arg-type]
        document_id=document_id,
        document_uuid=doc_uuid,
        issue_date=issue_date,
        issue_time=issue_time,
        currency_code=currency_code,
        referenced_document_id=referenced_document_id,
        referenced_document_uuid=referenced_document_uuid,
        supplier=supplier,
        customer=customer,
        lines=lines,
        tax_subtotals=tax_subtotals,
        withholdings=withholdings,
        line_extension_amount=line_extension_amount,
        tax_exclusive_amount=tax_exclusive_amount,
        tax_inclusive_amount=tax_inclusive_amount,
        allowance_total_amount=allowance_total_amount,
        payable_amount=payable_amount,
        total_iva_amount=total_iva_amount,
        total_withholding_amount=total_withholding_amount,
    )


def _create_mandatory_invoice(
    *,
    rng: random.Random,
    seq_num: int,
    spec: MandatoryInvoiceSeedSpec,
    start_date: date,
    end_date: date,
    seed: int,
) -> UblDocumentModel:
    supplier = _party_to_model(rng.choice(SYNTHETIC_SUPPLIERS))
    customer = _party_to_model(rng.choice(SYNTHETIC_CUSTOMERS))
    issue_date = _clamp_date(spec.preferred_date, start_date, end_date)
    issue_time = time(hour=rng.randint(8, 18), minute=rng.randint(0, 59), second=0)

    selected_items: list[SyntheticItemSpec] = []
    if spec.include_all_iva_rates:
        selected_items.extend(
            [
                rng.choice(ITEMS_IVA_0),
                rng.choice(ITEMS_IVA_5),
                rng.choice(ITEMS_IVA_19),
            ]
        )
    else:
        selected_items.extend(rng.sample(SYNTHETIC_ITEMS, k=2))

    lines: list[InvoiceLineModel] = []
    for idx, item in enumerate(selected_items, start=1):
        if spec.force_odd_rounding_quantities:
            qty = ODD_ROUNDING_QUANTITIES[(idx - 1) % len(ODD_ROUNDING_QUANTITIES)]
        else:
            qty = Decimal(rng.randint(1, 6))

        if spec.force_full_discount_line and idx == 1:
            discount_ratio = Decimal("1.00")
        elif idx == len(selected_items):
            discount_ratio = Decimal("0.10")
        else:
            discount_ratio = Decimal("0.00")

        lines.append(
            _build_line_model(
                line_number=idx,
                item=item,
                currency_code=spec.currency_code,
                quantity=qty,
                discount_ratio=discount_ratio,
            )
        )

    line_ext_sum = sum((ln.line_extension_amount for ln in lines), Decimal("0.00"))
    iva_sum = sum((ln.tax_amount for ln in lines), Decimal("0.00"))
    withholdings = (
        _build_withholdings(
            rng=rng,
            line_extension_amount=line_ext_sum,
            total_iva_amount=iva_sum,
            include_all_three=True,
        )
        if spec.include_withholdings
        else []
    )

    doc_id = f"SETT{issue_date.year}{seq_num:06d}"
    return _assemble_document(
        document_type="INVOICE",
        document_id=doc_id,
        issue_date=issue_date,
        issue_time=issue_time,
        currency_code=spec.currency_code,
        supplier=supplier,
        customer=customer,
        lines=lines,
        withholdings=withholdings,
        seed=seed,
    )


def _pick_random_issue_date(
    rng: random.Random,
    start_date: date,
    end_date: date,
    holiday_pool: list[date],
) -> date:
    total_days = (end_date - start_date).days
    if total_days <= 0:
        return start_date

    roll = rng.random()
    if holiday_pool and roll < 0.16:
        return rng.choice(holiday_pool)

    candidate = start_date + timedelta(days=rng.randint(0, total_days))
    if 0.16 <= roll < 0.34 and candidate.weekday() < 5:
        days_until_saturday = 5 - candidate.weekday()
        weekend_candidate = candidate + timedelta(days=days_until_saturday)
        if weekend_candidate <= end_date:
            return weekend_candidate
    return candidate


def _create_random_invoice(
    *,
    rng: random.Random,
    seq_num: int,
    start_date: date,
    end_date: date,
    holiday_pool: list[date],
    seed: int,
) -> UblDocumentModel:
    supplier = _party_to_model(rng.choice(SYNTHETIC_SUPPLIERS))
    customer = _party_to_model(rng.choice(SYNTHETIC_CUSTOMERS))
    currency_code: CurrencyCode = "USD" if rng.random() < 0.32 else "COP"
    issue_date = _pick_random_issue_date(rng, start_date, end_date, holiday_pool)
    issue_time = time(
        hour=rng.randint(7, 20),
        minute=rng.randint(0, 59),
        second=rng.randint(0, 59),
    )

    num_lines = rng.randint(1, 4)
    chosen_items = rng.sample(SYNTHETIC_ITEMS, k=num_lines)
    lines: list[InvoiceLineModel] = []

    for idx, item in enumerate(chosen_items, start=1):
        if rng.random() < 0.25:
            qty = rng.choice(ODD_ROUNDING_QUANTITIES)
        else:
            qty = Decimal(rng.randint(1, 12))

        disc_roll = rng.random()
        if disc_roll < 0.05 and num_lines > 1 and idx == 1:
            discount_ratio = Decimal("1.00")
        elif disc_roll < 0.30:
            discount_ratio = rng.choice(
                (Decimal("0.05"), Decimal("0.10"), Decimal("0.15"), Decimal("0.20"))
            )
        else:
            discount_ratio = Decimal("0.00")

        lines.append(
            _build_line_model(
                line_number=idx,
                item=item,
                currency_code=currency_code,
                quantity=qty,
                discount_ratio=discount_ratio,
            )
        )

    line_ext_sum = sum((ln.line_extension_amount for ln in lines), Decimal("0.00"))
    iva_sum = sum((ln.tax_amount for ln in lines), Decimal("0.00"))
    withholdings = (
        _build_withholdings(
            rng=rng,
            line_extension_amount=line_ext_sum,
            total_iva_amount=iva_sum,
            include_all_three=False,
        )
        if rng.random() < 0.55
        else []
    )

    doc_id = f"SETT{issue_date.year}{seq_num:06d}"
    return _assemble_document(
        document_type="INVOICE",
        document_id=doc_id,
        issue_date=issue_date,
        issue_time=issue_time,
        currency_code=currency_code,
        supplier=supplier,
        customer=customer,
        lines=lines,
        withholdings=withholdings,
        seed=seed,
    )


def _create_credit_note_from_invoice(
    *,
    rng: random.Random,
    cn_seq_num: int,
    source_invoice: UblDocumentModel,
    full_reversal: bool,
    end_date: date,
    seed: int,
) -> UblDocumentModel:
    days_offset = rng.randint(1, 12)
    cn_date = min(source_invoice.issue_date + timedelta(days=days_offset), end_date)
    cn_time = time(hour=rng.randint(9, 17), minute=rng.randint(0, 59), second=0)

    if full_reversal:
        cn_lines = list(source_invoice.lines)
        cn_withholdings = list(source_invoice.withholdings)
    else:
        source_line = source_invoice.lines[-1]
        partial_qty = max(
            Decimal("0.5000"),
            (source_line.quantity * Decimal("0.5")).quantize(Decimal("0.0001")),
        )
        gross = round_currency(partial_qty * source_line.unit_price)
        orig_gross = round_currency(source_line.quantity * source_line.unit_price)
        if orig_gross > Decimal("0.00") and source_line.line_allowance_amount > Decimal("0.00"):
            ratio = source_line.line_allowance_amount / orig_gross
            allowance = min(gross, round_currency(gross * ratio))
        else:
            allowance = Decimal("0.00")
        ext = gross - allowance
        tax = round_currency(ext * source_line.tax_percent / HUNDRED)

        cn_lines = [
            InvoiceLineModel(
                line_id="1",
                item_code=source_line.item_code,
                item_description=source_line.item_description,
                quantity=partial_qty,
                unit_price=source_line.unit_price,
                line_allowance_amount=allowance,
                line_extension_amount=ext,
                tax_scheme_code="01",
                tax_percent=source_line.tax_percent,
                tax_amount=tax,
            )
        ]
        cn_withholdings = []

    doc_id = f"NC{cn_date.year}{cn_seq_num:06d}"
    return _assemble_document(
        document_type="CREDIT_NOTE",
        document_id=doc_id,
        issue_date=cn_date,
        issue_time=cn_time,
        currency_code=source_invoice.currency_code,
        supplier=source_invoice.supplier,
        customer=source_invoice.customer,
        lines=cn_lines,
        withholdings=cn_withholdings,
        seed=seed,
        referenced_document_id=source_invoice.document_id,
        referenced_document_uuid=source_invoice.document_uuid,
    )


def _append_party_xml(parent: _XmlNode, wrapper_tag: str, party: PartyModel) -> None:
    wrapper = parent.add(wrapper_tag)
    party_el = wrapper.add("cac:Party")
    tax_scheme = party_el.add("cac:PartyTaxScheme")
    tax_scheme.add("cbc:RegistrationName", party.legal_name)
    tax_scheme.add(
        "cbc:CompanyID",
        party.nit,
        schemeID=party.dv,
        schemeName="31",
    )
    tax_scheme.add("cbc:TaxLevelCode", party.tax_regime_code)
    scheme = tax_scheme.add("cac:TaxScheme")
    scheme.add("cbc:ID", "01")
    scheme.add("cbc:Name", "IVA")


def build_ubl_xml_bytes(document: UblDocumentModel) -> bytes:
    """Serialize a validated UblDocumentModel into UTF-8 DIAN UBL 2.1 XML bytes."""
    is_invoice = document.document_type == "INVOICE"
    root_tag = "Invoice" if is_invoice else "CreditNote"
    default_ns = UBL_INVOICE_NS if is_invoice else UBL_CREDIT_NOTE_NS
    uuid_scheme = "CUFE-SHA384" if is_invoice else "CUDE-SHA384"
    customization_id = "10" if is_invoice else "20"

    root = _XmlNode(
        tag=root_tag,
        attrib={
            "xmlns": default_ns,
            "xmlns:cac": UBL_CAC_NS,
            "xmlns:cbc": UBL_CBC_NS,
        },
    )

    root.add("cbc:UBLVersionID", "UBL 2.1")
    root.add("cbc:CustomizationID", customization_id)
    root.add("cbc:ProfileExecutionID", "2")
    root.add("cbc:ID", document.document_id)
    root.add("cbc:UUID", document.document_uuid, schemeName=uuid_scheme)
    root.add("cbc:IssueDate", document.issue_date.isoformat())
    root.add("cbc:IssueTime", f"{document.issue_time.strftime('%H:%M:%S')}-05:00")

    if is_invoice:
        root.add("cbc:InvoiceTypeCode", document.type_code)
    else:
        root.add("cbc:CreditNoteTypeCode", document.type_code)

    root.add("cbc:DocumentCurrencyCode", document.currency_code)
    root.add("cbc:LineCountNumeric", str(len(document.lines)))

    if not is_invoice:
        billing_ref = root.add("cac:BillingReference")
        inv_ref = billing_ref.add("cac:InvoiceDocumentReference")
        inv_ref.add("cbc:ID", document.referenced_document_id or "")
        inv_ref.add(
            "cbc:UUID",
            document.referenced_document_uuid or "",
            schemeName="CUFE-SHA384",
        )

    _append_party_xml(root, "cac:AccountingSupplierParty", document.supplier)
    _append_party_xml(root, "cac:AccountingCustomerParty", document.customer)

    curr = document.currency_code

    tax_total = root.add("cac:TaxTotal")
    tax_total.add("cbc:TaxAmount", _fmt_money(document.total_iva_amount), currencyID=curr)
    for sub in document.tax_subtotals:
        sub_el = tax_total.add("cac:TaxSubtotal")
        sub_el.add("cbc:TaxableAmount", _fmt_money(sub.taxable_amount), currencyID=curr)
        sub_el.add("cbc:TaxAmount", _fmt_money(sub.tax_amount), currencyID=curr)
        cat_el = sub_el.add("cac:TaxCategory")
        cat_el.add("cbc:Percent", _fmt_rate(sub.tax_percent))
        scheme_el = cat_el.add("cac:TaxScheme")
        scheme_el.add("cbc:ID", sub.tax_scheme_code)
        scheme_el.add("cbc:Name", sub.tax_scheme_name)

    for wht in document.withholdings:
        wht_total = root.add("cac:WithholdingTaxTotal")
        wht_total.add("cbc:TaxAmount", _fmt_money(wht.tax_amount), currencyID=curr)
        wht_sub = wht_total.add("cac:TaxSubtotal")
        wht_sub.add("cbc:TaxableAmount", _fmt_money(wht.taxable_amount), currencyID=curr)
        wht_sub.add("cbc:TaxAmount", _fmt_money(wht.tax_amount), currencyID=curr)
        wht_cat = wht_sub.add("cac:TaxCategory")
        wht_cat.add("cbc:Percent", _fmt_rate(wht.tax_percent))
        wht_scheme = wht_cat.add("cac:TaxScheme")
        wht_scheme.add("cbc:ID", wht.tax_scheme_code)
        wht_scheme.add("cbc:Name", wht.tax_scheme_name)

    monetary = root.add("cac:LegalMonetaryTotal")
    monetary.add(
        "cbc:LineExtensionAmount",
        _fmt_money(document.line_extension_amount),
        currencyID=curr,
    )
    monetary.add(
        "cbc:TaxExclusiveAmount",
        _fmt_money(document.tax_exclusive_amount),
        currencyID=curr,
    )
    monetary.add(
        "cbc:TaxInclusiveAmount",
        _fmt_money(document.tax_inclusive_amount),
        currencyID=curr,
    )
    monetary.add(
        "cbc:AllowanceTotalAmount",
        _fmt_money(document.allowance_total_amount),
        currencyID=curr,
    )
    monetary.add(
        "cbc:PayableAmount",
        _fmt_money(document.payable_amount),
        currencyID=curr,
    )

    line_tag = "cac:InvoiceLine" if is_invoice else "cac:CreditNoteLine"
    qty_tag = "cbc:InvoicedQuantity" if is_invoice else "cbc:CreditedQuantity"

    for line in document.lines:
        line_el = root.add(line_tag)
        line_el.add("cbc:ID", line.line_id)
        line_el.add(qty_tag, _fmt_qty(line.quantity), unitCode="94")
        line_el.add(
            "cbc:LineExtensionAmount",
            _fmt_money(line.line_extension_amount),
            currencyID=curr,
        )

        if line.line_allowance_amount > Decimal("0.00"):
            gross = line.line_extension_amount + line.line_allowance_amount
            ac_el = line_el.add("cac:AllowanceCharge")
            ac_el.add("cbc:ChargeIndicator", "false")
            ac_el.add(
                "cbc:AllowanceChargeReason",
                "DESCUENTO COMERCIAL SINTETICO",
            )
            ac_el.add("cbc:Amount", _fmt_money(line.line_allowance_amount), currencyID=curr)
            ac_el.add("cbc:BaseAmount", _fmt_money(gross), currencyID=curr)

        line_tax = line_el.add("cac:TaxTotal")
        line_tax.add("cbc:TaxAmount", _fmt_money(line.tax_amount), currencyID=curr)
        line_sub = line_tax.add("cac:TaxSubtotal")
        line_sub.add(
            "cbc:TaxableAmount",
            _fmt_money(line.line_extension_amount),
            currencyID=curr,
        )
        line_sub.add("cbc:TaxAmount", _fmt_money(line.tax_amount), currencyID=curr)
        line_cat = line_sub.add("cac:TaxCategory")
        line_cat.add("cbc:Percent", _fmt_rate(line.tax_percent))
        line_scheme = line_cat.add("cac:TaxScheme")
        line_scheme.add("cbc:ID", line.tax_scheme_code)
        line_scheme.add("cbc:Name", "IVA")

        item_el = line_el.add("cac:Item")
        item_el.add("cbc:Description", line.item_description)
        std_id = item_el.add("cac:StandardItemIdentification")
        std_id.add("cbc:ID", line.item_code)

        price_el = line_el.add("cac:Price")
        price_el.add("cbc:PriceAmount", _fmt_qty(line.unit_price), currencyID=curr)
        price_el.add("cbc:BaseQuantity", "1.0000", unitCode="94")

    xml_text = f'<?xml version="1.0" encoding="UTF-8"?>\n{root.render()}\n'
    return xml_text.encode("utf-8")


def generate_synthetic_documents(
    *,
    count: int = 280,
    seed: int = 2025,
    start_date: date = date(2025, 1, 1),
    end_date: date = date(2025, 12, 31),
) -> list[UblDocumentModel]:
    """Generate a deterministic list of validated synthetic UblDocumentModel instances."""
    if count < 1:
        raise ValueError(f"count must be >= 1, got {count}.")
    if end_date < start_date:
        raise ValueError(f"end_date ({end_date}) must be >= start_date ({start_date}).")

    rng = random.Random(seed)
    holiday_pool = [
        holiday for holiday in COLOMBIAN_HOLIDAYS_2025 if start_date <= holiday <= end_date
    ]

    if count <= 3:
        target_credit_notes = 1 if count >= 2 else 0
    else:
        target_credit_notes = max(2, round(count * 0.15))
        target_credit_notes = min(target_credit_notes, count - 1)

    target_invoices = count - target_credit_notes
    invoices: list[UblDocumentModel] = []

    mandatory_to_use = min(target_invoices, len(MANDATORY_EDGE_INVOICES_2025))
    for idx in range(mandatory_to_use):
        invoices.append(
            _create_mandatory_invoice(
                rng=rng,
                seq_num=idx + 1,
                spec=MANDATORY_EDGE_INVOICES_2025[idx],
                start_date=start_date,
                end_date=end_date,
                seed=seed,
            )
        )

    for seq_num in range(mandatory_to_use + 1, target_invoices + 1):
        invoices.append(
            _create_random_invoice(
                rng=rng,
                seq_num=seq_num,
                start_date=start_date,
                end_date=end_date,
                holiday_pool=holiday_pool,
                seed=seed,
            )
        )

    credit_notes: list[UblDocumentModel] = []
    eligible_invoices = [
        inv for inv in invoices if inv.payable_amount > Decimal("0.00")
    ] or invoices

    for cn_idx in range(1, target_credit_notes + 1):
        if cn_idx == 1:
            source_inv = eligible_invoices[0]
            full_reversal = True
        elif cn_idx == 2:
            source_inv = eligible_invoices[min(1, len(eligible_invoices) - 1)]
            full_reversal = False
        else:
            source_inv = rng.choice(eligible_invoices)
            full_reversal = rng.random() < 0.35

        credit_notes.append(
            _create_credit_note_from_invoice(
                rng=rng,
                cn_seq_num=cn_idx,
                source_invoice=source_inv,
                full_reversal=full_reversal,
                end_date=end_date,
                seed=seed,
            )
        )

    return [*invoices, *credit_notes]


def build_sample_xml_payloads(seed: int = 2025) -> dict[str, bytes]:
    """Generate the 4 deterministic reference XML files for data/sample/."""
    rng = random.Random(seed)

    cop_invoice = _create_mandatory_invoice(
        rng=rng,
        seq_num=1,
        spec=MANDATORY_EDGE_INVOICES_2025[0],
        start_date=date(2025, 1, 1),
        end_date=date(2025, 12, 31),
        seed=seed,
    )
    usd_holiday_invoice = _create_mandatory_invoice(
        rng=rng,
        seq_num=2,
        spec=MANDATORY_EDGE_INVOICES_2025[3],
        start_date=date(2025, 1, 1),
        end_date=date(2025, 12, 31),
        seed=seed,
    )
    partial_credit_note = _create_credit_note_from_invoice(
        rng=rng,
        cn_seq_num=1,
        source_invoice=cop_invoice,
        full_reversal=False,
        end_date=date(2025, 12, 31),
        seed=seed,
    )

    cop_bytes = build_ubl_xml_bytes(cop_invoice)
    usd_bytes = build_ubl_xml_bytes(usd_holiday_invoice)
    cn_bytes = build_ubl_xml_bytes(partial_credit_note)
    malformed_bytes = build_malformed_xml_bytes(cop_bytes, MalformedKind.TRUNCATED_XML)

    return {
        "invoice_cop_standard.xml": cop_bytes,
        "invoice_usd_holiday.xml": usd_bytes,
        "credit_note_partial.xml": cn_bytes,
        "malformed_truncated.xml": malformed_bytes,
    }


def generate_synthetic_batch(
    output_dir: Path,
    *,
    count: int = 280,
    seed: int = 2025,
    start_date: date = date(2025, 1, 1),
    end_date: date = date(2025, 12, 31),
    include_malformed: bool = False,
) -> GenerationSummary:
    """Write a deterministic synthetic batch of DIAN UBL 2.1 XML files to output_dir."""
    output_dir.mkdir(parents=True, exist_ok=True)
    documents = generate_synthetic_documents(
        count=count,
        seed=seed,
        start_date=start_date,
        end_date=end_date,
    )

    invoices_count = 0
    credit_notes_count = 0
    first_invoice_bytes: bytes | None = None

    for doc in documents:
        xml_bytes = build_ubl_xml_bytes(doc)
        if doc.document_type == "INVOICE":
            prefix = "inv"
            invoices_count += 1
            if first_invoice_bytes is None:
                first_invoice_bytes = xml_bytes
        else:
            prefix = "cn"
            credit_notes_count += 1

        file_path = output_dir / f"{prefix}_{doc.document_id}.xml"
        file_path.write_bytes(xml_bytes)

    malformed_count = 0
    if include_malformed and first_invoice_bytes is not None:
        malformed_specs = (
            ("malformed_01_truncated.xml", MalformedKind.TRUNCATED_XML),
            ("malformed_02_invalid_namespace.xml", MalformedKind.INVALID_NAMESPACE),
            ("malformed_03_missing_monetary_total.xml", MalformedKind.MISSING_MONETARY_TOTAL),
        )
        for filename, kind in malformed_specs:
            corrupted = build_malformed_xml_bytes(first_invoice_bytes, kind)
            (output_dir / filename).write_bytes(corrupted)
            malformed_count += 1

    return GenerationSummary(
        output_dir=output_dir,
        seed=seed,
        total_valid_documents=len(documents),
        invoices_count=invoices_count,
        credit_notes_count=credit_notes_count,
        malformed_count=malformed_count,
    )
