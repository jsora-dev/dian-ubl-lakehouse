"""Strict Pydantic v2 contracts with exact Decimal precision for DIAN UBL 2.1."""

from datetime import date, time
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from functools import partial
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator

DocumentType = Literal["INVOICE", "CREDIT_NOTE"]
DocumentTypeCode = Literal["01", "91"]
CurrencyCode = Literal["COP", "USD"]
WithholdingSchemeCode = Literal["05", "06", "07"]

TWO_DECIMALS = Decimal("0.01")
FOUR_DECIMALS = Decimal("0.0001")
SIX_DECIMALS = Decimal("0.000001")
HUNDRED = Decimal("100")

_DIAN_MOD11_PRIMES: tuple[int, ...] = (
    3,
    7,
    13,
    17,
    19,
    23,
    29,
    37,
    41,
    43,
    47,
    53,
    59,
    67,
    71,
)


def round_currency(value: Decimal) -> Decimal:
    """Round a Decimal to 2 fractional digits using standard half-up fiscal rounding."""
    return value.quantize(TWO_DECIMALS, rounding=ROUND_HALF_UP)


def compute_dian_dv(nit: str) -> str:
    """Compute official Colombian DIAN modulo-11 check digit for a numeric NIT."""
    cleaned = nit.strip()
    if not cleaned.isdigit() or not (6 <= len(cleaned) <= 15):
        raise ValueError(f"NIT must contain 6 to 15 numeric digits, got '{nit}'.")
    weighted_sum = sum(
        int(digit) * weight
        for digit, weight in zip(reversed(cleaned), _DIAN_MOD11_PRIMES, strict=False)
    )
    remainder = weighted_sum % 11
    check_digit = remainder if remainder in (0, 1) else 11 - remainder
    return str(check_digit)


def _coerce_strict_decimal(value: object, *, quantum: Decimal) -> Decimal:
    """Convert str, int, or Decimal into quantized Decimal while rejecting float and bool."""
    if isinstance(value, (float, bool)):
        raise ValueError(
            "Float and boolean values are forbidden for monetary, quantity, or tax rate fields."
        )
    if isinstance(value, Decimal):
        parsed = value
    elif isinstance(value, int):
        parsed = Decimal(value)
    elif isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise ValueError("Numeric string cannot be empty.")
        try:
            parsed = Decimal(stripped)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid Decimal literal '{value}'.") from exc
    else:
        raise ValueError(f"Unsupported numeric type '{type(value).__name__}'.")

    if not parsed.is_finite():
        raise ValueError("Non-finite Decimal values (NaN or Infinity) are forbidden.")

    quantized = parsed.quantize(quantum, rounding=ROUND_HALF_UP)
    if parsed != quantized:
        raise ValueError(f"Value '{parsed}' exceeds maximum allowed scale '{quantum}'.")
    return quantized


MonetaryDecimal = Annotated[
    Decimal,
    BeforeValidator(partial(_coerce_strict_decimal, quantum=TWO_DECIMALS)),
    Field(ge=Decimal("0.00"), allow_inf_nan=False),
]

QuantityDecimal = Annotated[
    Decimal,
    BeforeValidator(partial(_coerce_strict_decimal, quantum=FOUR_DECIMALS)),
    Field(gt=Decimal("0.0000"), allow_inf_nan=False),
]

UnitPriceDecimal = Annotated[
    Decimal,
    BeforeValidator(partial(_coerce_strict_decimal, quantum=FOUR_DECIMALS)),
    Field(ge=Decimal("0.0000"), allow_inf_nan=False),
]

RateDecimal = Annotated[
    Decimal,
    BeforeValidator(partial(_coerce_strict_decimal, quantum=SIX_DECIMALS)),
    Field(ge=Decimal("0.000000"), le=Decimal("100.000000"), allow_inf_nan=False),
]


class PartyModel(BaseModel):
    """Synthetic supplier or customer tax identification block."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    nit: str = Field(min_length=6, max_length=15)
    dv: str = Field(min_length=1, max_length=1)
    legal_name: str = Field(min_length=1)
    tax_regime_code: str = Field(default="48", min_length=1)

    @field_validator("nit", "dv", "legal_name", "tax_regime_code", mode="before")
    @classmethod
    def _strip_strings(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @model_validator(mode="after")
    def _validate_nit_and_dv(self) -> "PartyModel":
        expected_dv = compute_dian_dv(self.nit)
        if self.dv != expected_dv:
            raise ValueError(
                f"Invalid DIAN check digit '{self.dv}' for NIT '{self.nit}'; "
                f"expected '{expected_dv}'."
            )
        return self


class TaxSubtotalModel(BaseModel):
    """Document-level IVA subtotal grouped by tax rate."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tax_scheme_code: Literal["01"] = "01"
    tax_scheme_name: str = Field(default="IVA", min_length=1)
    tax_percent: RateDecimal
    taxable_amount: MonetaryDecimal
    tax_amount: MonetaryDecimal


class WithholdingTaxModel(BaseModel):
    """Informative withholding tax subtotal (ReteIVA 05, ReteFuente 06, ReteICA 07)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tax_scheme_code: WithholdingSchemeCode
    tax_scheme_name: str = Field(min_length=1)
    tax_percent: RateDecimal
    taxable_amount: MonetaryDecimal
    tax_amount: MonetaryDecimal

    @model_validator(mode="after")
    def _validate_withholding_math(self) -> "WithholdingTaxModel":
        expected_tax = round_currency(self.taxable_amount * self.tax_percent / HUNDRED)
        if self.tax_amount != expected_tax:
            raise ValueError(
                f"Withholding tax amount mismatch for scheme '{self.tax_scheme_code}': "
                f"got {self.tax_amount}, expected {expected_tax}."
            )
        return self


class InvoiceLineModel(BaseModel):
    """Line-level item detail for an Invoice or CreditNote."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    line_id: str = Field(min_length=1)
    item_code: str = Field(min_length=1)
    item_description: str = Field(min_length=1)
    quantity: QuantityDecimal
    unit_price: UnitPriceDecimal
    line_allowance_amount: MonetaryDecimal = Decimal("0.00")
    line_extension_amount: MonetaryDecimal
    tax_scheme_code: Literal["01"] = "01"
    tax_percent: RateDecimal
    tax_amount: MonetaryDecimal

    @field_validator("line_id", "item_code", "item_description", mode="before")
    @classmethod
    def _strip_text(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @model_validator(mode="after")
    def _validate_line_accounting(self) -> "InvoiceLineModel":
        gross_amount = round_currency(self.quantity * self.unit_price)
        if self.line_allowance_amount > gross_amount:
            raise ValueError(
                f"Line '{self.line_id}' allowance ({self.line_allowance_amount}) "
                f"exceeds gross amount ({gross_amount})."
            )
        expected_extension = gross_amount - self.line_allowance_amount
        if self.line_extension_amount != expected_extension:
            raise ValueError(
                f"Line '{self.line_id}' extension ({self.line_extension_amount}) "
                f"does not match gross - allowance ({expected_extension})."
            )
        expected_tax = round_currency(self.line_extension_amount * self.tax_percent / HUNDRED)
        if self.tax_amount != expected_tax:
            raise ValueError(
                f"Line '{self.line_id}' IVA amount ({self.tax_amount}) "
                f"does not match expected ({expected_tax})."
            )
        return self


class UblDocumentModel(BaseModel):
    """Validated DIAN UBL 2.1 electronic Invoice (01) or CreditNote (91)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    document_type: DocumentType
    type_code: DocumentTypeCode
    document_id: str = Field(min_length=1)
    document_uuid: str = Field(min_length=16, max_length=128)
    issue_date: date
    issue_time: time
    currency_code: CurrencyCode
    referenced_document_id: str | None = None
    referenced_document_uuid: str | None = None
    supplier: PartyModel
    customer: PartyModel
    lines: list[InvoiceLineModel] = Field(min_length=1)
    tax_subtotals: list[TaxSubtotalModel] = Field(min_length=1)
    withholdings: list[WithholdingTaxModel] = Field(default_factory=list)
    line_extension_amount: MonetaryDecimal
    tax_exclusive_amount: MonetaryDecimal
    tax_inclusive_amount: MonetaryDecimal
    allowance_total_amount: MonetaryDecimal = Decimal("0.00")
    payable_amount: MonetaryDecimal
    total_iva_amount: MonetaryDecimal
    total_withholding_amount: MonetaryDecimal = Decimal("0.00")

    @field_validator("issue_time", mode="after")
    @classmethod
    def _normalize_issue_time(cls, value: time) -> time:
        if value.tzinfo is not None:
            return value.replace(tzinfo=None)
        return value

    @field_validator(
        "document_id",
        "document_uuid",
        "referenced_document_id",
        "referenced_document_uuid",
        mode="before",
    )
    @classmethod
    def _strip_identifiers(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value

    @model_validator(mode="after")
    def _validate_document_reconciliation(self) -> "UblDocumentModel":
        if self.document_type == "INVOICE":
            if self.type_code != "01":
                raise ValueError("INVOICE documents must declare type_code '01'.")
            if self.referenced_document_id is not None or self.referenced_document_uuid is not None:
                raise ValueError("Standard INVOICE documents must not carry a BillingReference.")
        else:
            if self.type_code != "91":
                raise ValueError("CREDIT_NOTE documents must declare type_code '91'.")
            if not self.referenced_document_id or not self.referenced_document_uuid:
                raise ValueError(
                    "CREDIT_NOTE documents require referenced_document_id and "
                    "referenced_document_uuid."
                )

        line_ids = [line.line_id for line in self.lines]
        if len(line_ids) != len(set(line_ids)):
            raise ValueError("Duplicate line_id values found within UBL document.")

        sum_line_extensions = sum(
            (line.line_extension_amount for line in self.lines), Decimal("0.00")
        )
        sum_line_iva = sum((line.tax_amount for line in self.lines), Decimal("0.00"))
        sum_subtotal_base = sum((sub.taxable_amount for sub in self.tax_subtotals), Decimal("0.00"))
        sum_subtotal_iva = sum((sub.tax_amount for sub in self.tax_subtotals), Decimal("0.00"))
        sum_withholdings = sum((w.tax_amount for w in self.withholdings), Decimal("0.00"))

        lines_by_rate: dict[Decimal, tuple[Decimal, Decimal]] = {}
        for line in self.lines:
            prev_base, prev_tax = lines_by_rate.get(
                line.tax_percent, (Decimal("0.00"), Decimal("0.00"))
            )
            lines_by_rate[line.tax_percent] = (
                prev_base + line.line_extension_amount,
                prev_tax + line.tax_amount,
            )

        subtotals_by_rate: dict[Decimal, tuple[Decimal, Decimal]] = {}
        for sub in self.tax_subtotals:
            if sub.tax_percent in subtotals_by_rate:
                raise ValueError(
                    f"Duplicate IVA TaxSubtotal found for tax_percent {sub.tax_percent}."
                )
            subtotals_by_rate[sub.tax_percent] = (sub.taxable_amount, sub.tax_amount)

        if subtotals_by_rate != lines_by_rate:
            raise ValueError(
                "Document TaxSubtotal breakdown does not match aggregated line bases and IVA."
            )

        if self.line_extension_amount != sum_line_extensions:
            raise ValueError(
                f"Header line_extension_amount ({self.line_extension_amount}) "
                f"does not match sum of lines ({sum_line_extensions})."
            )
        if self.tax_exclusive_amount != sum_subtotal_base:
            raise ValueError(
                f"Header tax_exclusive_amount ({self.tax_exclusive_amount}) "
                f"does not match sum of taxable bases ({sum_subtotal_base})."
            )
        if self.total_iva_amount != sum_line_iva or self.total_iva_amount != sum_subtotal_iva:
            raise ValueError(
                f"Header total_iva_amount ({self.total_iva_amount}) "
                f"does not reconcile with line IVA ({sum_line_iva})."
            )
        expected_tax_inclusive = self.line_extension_amount + self.total_iva_amount
        if self.tax_inclusive_amount != expected_tax_inclusive:
            raise ValueError(
                f"Header tax_inclusive_amount ({self.tax_inclusive_amount}) "
                f"does not equal line_extension + total_iva ({expected_tax_inclusive})."
            )
        if self.allowance_total_amount > self.tax_inclusive_amount:
            raise ValueError("Header allowance_total_amount cannot exceed tax_inclusive_amount.")
        expected_payable = self.tax_inclusive_amount - self.allowance_total_amount
        if self.payable_amount != expected_payable:
            raise ValueError(
                f"Header payable_amount ({self.payable_amount}) must equal "
                f"tax_inclusive - allowance_total ({expected_payable}); "
                "informative withholdings must not be subtracted."
            )
        if self.total_withholding_amount != sum_withholdings:
            raise ValueError(
                f"Header total_withholding_amount ({self.total_withholding_amount}) "
                f"does not match sum of withholdings ({sum_withholdings})."
            )

        reteiva_base_sum = Decimal("0.00")
        for w in self.withholdings:
            if w.tax_scheme_code == "05":
                if w.taxable_amount > self.total_iva_amount:
                    raise ValueError(
                        f"ReteIVA ('05') taxable_amount ({w.taxable_amount}) cannot exceed "
                        f"header total_iva_amount ({self.total_iva_amount})."
                    )
                reteiva_base_sum += w.taxable_amount
            elif w.tax_scheme_code in {"06", "07"} and (
                w.taxable_amount > self.tax_exclusive_amount
            ):
                raise ValueError(
                    f"Withholding ('{w.tax_scheme_code}') taxable_amount ({w.taxable_amount}) "
                    f"cannot exceed header tax_exclusive_amount ({self.tax_exclusive_amount})."
                )
        if reteiva_base_sum > self.total_iva_amount:
            raise ValueError(
                f"Sum of ReteIVA ('05') taxable bases ({reteiva_base_sum}) cannot exceed "
                f"header total_iva_amount ({self.total_iva_amount})."
            )
        return self
