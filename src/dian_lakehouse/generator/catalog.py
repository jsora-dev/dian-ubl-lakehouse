"""100% synthetic fiscal catalogs and 2025 Colombian public holidays."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from dian_lakehouse.ingestion.models import WithholdingSchemeCode, compute_dian_dv

SYNTHETIC_NIT_MIN = 999_000_001
SYNTHETIC_NIT_MAX = 999_000_099


@dataclass(frozen=True, slots=True)
class SyntheticPartySpec:
    """Synthetic company profile strictly within reserved fictitious NIT range."""

    nit: str
    dv: str
    legal_name: str
    tax_regime_code: str = "48"


@dataclass(frozen=True, slots=True)
class SyntheticItemSpec:
    """Synthetic catalog product or service with Colombian IVA rate."""

    item_code: str
    description: str
    cop_unit_price: Decimal
    usd_unit_price: Decimal
    iva_percent: Decimal


@dataclass(frozen=True, slots=True)
class WithholdingRuleSpec:
    """Synthetic Colombian informative withholding rule."""

    scheme_code: WithholdingSchemeCode
    scheme_name: str
    percent: Decimal
    applies_to_iva: bool = False


def make_synthetic_party(
    nit_number: int,
    legal_name: str,
    tax_regime_code: str = "48",
) -> SyntheticPartySpec:
    """Build a synthetic party enforcing the reserved 999000001-999000099 NIT range."""
    if not (SYNTHETIC_NIT_MIN <= nit_number <= SYNTHETIC_NIT_MAX):
        raise ValueError(
            f"Synthetic NIT {nit_number} must stay within {SYNTHETIC_NIT_MIN}-{SYNTHETIC_NIT_MAX}."
        )
    nit_str = str(nit_number)
    return SyntheticPartySpec(
        nit=nit_str,
        dv=compute_dian_dv(nit_str),
        legal_name=legal_name,
        tax_regime_code=tax_regime_code,
    )


SYNTHETIC_SUPPLIERS: tuple[SyntheticPartySpec, ...] = (
    make_synthetic_party(999_000_001, "COMERCIALIZADORA SINTETICA ANDINA S.A.S."),
    make_synthetic_party(999_000_002, "TECNOLOGIA DEMO DEL PACIFICO S.A.S."),
    make_synthetic_party(999_000_003, "SUMINISTROS FICTICIOS DEL CARIBE LTDA."),
    make_synthetic_party(999_000_004, "LOGISTICA SIMULADA ORIENTAL S.A."),
    make_synthetic_party(999_000_005, "SERVICIOS EMPRESARIALES SINTETICOS S.A.S."),
    make_synthetic_party(999_000_006, "AGROINDUSTRIA DEMO CAFETERA S.A.S."),
)

SYNTHETIC_CUSTOMERS: tuple[SyntheticPartySpec, ...] = (
    make_synthetic_party(999_000_011, "DISTRIBUIDORA SINTETICA DEL NORTE S.A.S."),
    make_synthetic_party(999_000_012, "MANUFACTURAS DEMO SABANA S.A.S."),
    make_synthetic_party(999_000_013, "OPERADORA COMERCIAL FICTICIA LTDA."),
    make_synthetic_party(999_000_014, "INGENIERIA SIMULADA DE ANTIOQUIA S.A.S."),
    make_synthetic_party(999_000_015, "IMPORTADORA SINTETICA DEL VALLE S.A."),
    make_synthetic_party(999_000_016, "CONSULTORIA DEMO METROPOLITANA S.A.S."),
    make_synthetic_party(999_000_017, "SOLUCIONES DIGITALES FICTICIAS S.A.S."),
    make_synthetic_party(999_000_018, "COMERCIO MAYORISTA SINTETICO LTDA."),
    make_synthetic_party(999_000_019, "PROYECTOS INDUSTRIALES DEMO S.A.S."),
    make_synthetic_party(999_000_020, "ALMACENES SINTETICOS DEL CENTRO S.A."),
    make_synthetic_party(999_000_021, "TRANSPORTE DE CARGA FICTICIO S.A.S.", "49"),
    make_synthetic_party(999_000_022, "ENERGIA RENOVABLE SIMULADA S.A.S."),
)

SYNTHETIC_ITEMS: tuple[SyntheticItemSpec, ...] = (
    # IVA 0 % (Exento / Excluido)
    SyntheticItemSpec(
        item_code="SRV-CLOUD-001",
        description="SERVICIO SINTETICO COMPUTO NUBE EXCLUIDO",
        cop_unit_price=Decimal("1850000.0000"),
        usd_unit_price=Decimal("450.0000"),
        iva_percent=Decimal("0.000000"),
    ),
    SyntheticItemSpec(
        item_code="AGR-INS-002",
        description="INSUMO AGRICOLA SINTETICO EXENTO",
        cop_unit_price=Decimal("320000.0000"),
        usd_unit_price=Decimal("78.5000"),
        iva_percent=Decimal("0.000000"),
    ),
    SyntheticItemSpec(
        item_code="EDU-CAP-003",
        description="CAPACITACION TECNICA CORPORATIVA EXCLUIDA",
        cop_unit_price=Decimal("950000.0000"),
        usd_unit_price=Decimal("230.0000"),
        iva_percent=Decimal("0.000000"),
    ),
    # IVA 5 % (Tarifa diferencial)
    SyntheticItemSpec(
        item_code="ALM-CAF-004",
        description="CAFE TOSTADO INSTITUCIONAL SINTETICO",
        cop_unit_price=Decimal("145330.0000"),
        usd_unit_price=Decimal("35.2500"),
        iva_percent=Decimal("5.000000"),
    ),
    SyntheticItemSpec(
        item_code="EQP-ELE-005",
        description="COMPONENTE ELECTRICO EFICIENCIA SINTETICO",
        cop_unit_price=Decimal("680750.0000"),
        usd_unit_price=Decimal("165.4000"),
        iva_percent=Decimal("5.000000"),
    ),
    SyntheticItemSpec(
        item_code="MED-SUM-006",
        description="SUMINISTRO HOSPITALARIO DEMO TARIFA CINCO",
        cop_unit_price=Decimal("412900.0000"),
        usd_unit_price=Decimal("99.8000"),
        iva_percent=Decimal("5.000000"),
    ),
    # IVA 19 % (Tarifa general)
    SyntheticItemSpec(
        item_code="LIC-ERP-007",
        description="LICENCIA ANUAL ERP SINTETICO EMPRESARIAL",
        cop_unit_price=Decimal("4250000.0000"),
        usd_unit_price=Decimal("1025.0000"),
        iva_percent=Decimal("19.000000"),
    ),
    SyntheticItemSpec(
        item_code="SRV-CON-008",
        description="CONSULTORIA ARQUITECTURA DE DATOS SINTETICA",
        cop_unit_price=Decimal("2750330.0000"),
        usd_unit_price=Decimal("665.7500"),
        iva_percent=Decimal("19.000000"),
    ),
    SyntheticItemSpec(
        item_code="HW-SRV-009",
        description="SERVIDOR RACK SINTETICO PROCESAMIENTO",
        cop_unit_price=Decimal("8900000.0000"),
        usd_unit_price=Decimal("2150.0000"),
        iva_percent=Decimal("19.000000"),
    ),
    SyntheticItemSpec(
        item_code="LOG-TRN-010",
        description="SERVICIO INTEGRAL ALMACENAJE DEMO",
        cop_unit_price=Decimal("1120450.0000"),
        usd_unit_price=Decimal("271.3000"),
        iva_percent=Decimal("19.000000"),
    ),
    SyntheticItemSpec(
        item_code="MNT-IND-011",
        description="MANTENIMIENTO PREVENTIVO PLANTA SINTETICA",
        cop_unit_price=Decimal("1640000.0000"),
        usd_unit_price=Decimal("398.0000"),
        iva_percent=Decimal("19.000000"),
    ),
    SyntheticItemSpec(
        item_code="SEG-MON-012",
        description="MONITOREO ELECTRONICO REMOTO SINTETICO",
        cop_unit_price=Decimal("790150.0000"),
        usd_unit_price=Decimal("191.6000"),
        iva_percent=Decimal("19.000000"),
    ),
)

ITEMS_IVA_0: tuple[SyntheticItemSpec, ...] = tuple(
    item for item in SYNTHETIC_ITEMS if item.iva_percent == Decimal("0.000000")
)
ITEMS_IVA_5: tuple[SyntheticItemSpec, ...] = tuple(
    item for item in SYNTHETIC_ITEMS if item.iva_percent == Decimal("5.000000")
)
ITEMS_IVA_19: tuple[SyntheticItemSpec, ...] = tuple(
    item for item in SYNTHETIC_ITEMS if item.iva_percent == Decimal("19.000000")
)

WITHHOLDING_RETEIVA_15 = WithholdingRuleSpec(
    scheme_code="05",
    scheme_name="ReteIVA",
    percent=Decimal("15.000000"),
    applies_to_iva=True,
)

WITHHOLDING_RETEFUENTE_OPTIONS: tuple[WithholdingRuleSpec, ...] = (
    WithholdingRuleSpec("06", "ReteFuente", Decimal("2.500000")),
    WithholdingRuleSpec("06", "ReteFuente", Decimal("3.500000")),
    WithholdingRuleSpec("06", "ReteFuente", Decimal("11.000000")),
)

WITHHOLDING_RETEICA_OPTIONS: tuple[WithholdingRuleSpec, ...] = (
    WithholdingRuleSpec("07", "ReteICA", Decimal("0.966000")),
    WithholdingRuleSpec("07", "ReteICA", Decimal("1.104000")),
)

# Official Colombian public holidays in 2025 (fixed + Semana Santa + Ley Emiliani Mondays)
COLOMBIAN_HOLIDAYS_2025: tuple[date, ...] = (
    date(2025, 1, 1),  # Ano Nuevo (fijo)
    date(2025, 1, 6),  # Reyes Magos (Ley Emiliani)
    date(2025, 3, 24),  # San Jose (Ley Emiliani)
    date(2025, 4, 17),  # Jueves Santo
    date(2025, 4, 18),  # Viernes Santo
    date(2025, 5, 1),  # Dia del Trabajo (fijo)
    date(2025, 6, 2),  # Ascension del Senor (Ley Emiliani)
    date(2025, 6, 23),  # Corpus Christi (Ley Emiliani)
    date(2025, 6, 30),  # Sagrado Corazon / San Pedro y San Pablo (Ley Emiliani)
    date(2025, 7, 20),  # Dia de la Independencia (fijo)
    date(2025, 8, 7),  # Batalla de Boyaca (fijo)
    date(2025, 8, 18),  # Asuncion de la Virgen (Ley Emiliani)
    date(2025, 10, 13),  # Dia de la Raza (Ley Emiliani)
    date(2025, 11, 3),  # Todos los Santos (Ley Emiliani)
    date(2025, 11, 17),  # Independencia de Cartagena (Ley Emiliani)
    date(2025, 12, 8),  # Inmaculada Concepcion (fijo)
    date(2025, 12, 25),  # Navidad (fijo)
)

COLOMBIAN_HOLIDAYS_2025_SET: frozenset[date] = frozenset(COLOMBIAN_HOLIDAYS_2025)


def is_colombian_holiday_2025(target_date: date) -> bool:
    """Return True if target_date is an official 2025 Colombian public holiday."""
    return target_date in COLOMBIAN_HOLIDAYS_2025_SET


def is_non_business_day_co(target_date: date) -> bool:
    """Return True if target_date falls on a weekend or a 2025 Colombian holiday."""
    return target_date.weekday() >= 5 or is_colombian_holiday_2025(target_date)
