from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.search import ParsedQueryOut, SearchSuggestionOut


class TransactionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    city: str
    raw_address: str
    street: str
    street_number: str | None
    complement: str | None
    postal_code: str | None
    neighborhood: str
    construction_year: int | None
    land_area: float | None
    built_area_acquired: float | None
    acquired_area_total: float | None
    finish_standard: str | None
    acquired_fraction: float | None
    construction_type: str | None
    occupation_type: str | None
    declared_value: float
    calc_base_value: float
    zoning: str | None
    settlement_date: date
    created_at: datetime
    # Contrato da planta quitado anos depois: preço do lançamento, fora das
    # estatísticas. Ver `app.domain.late_registration`.
    late_registration: bool = False
    late_registration_confidence: str | None = None
    portal_building_id: int | None = None
    condo_match_status: str = "pending"
    condo_match_score: int | None = None
    condo_match_evidence: list[str] | None = None
    condo_match_candidates: list[int] | None = None
    portal_condo_min_area_m2: float | None = None
    portal_condo_max_area_m2: float | None = None
    # Saída, não dado gravado: o nominal continua sendo a única verdade e a
    # única entrada da referência de preço. Nulo quando o mês da quitação não
    # tem índice publicado.
    declared_value_corrected: float | None = None
    price_per_m2_corrected: float | None = None


class TransactionList(BaseModel):
    total: int
    items: list[TransactionOut]
    # Mesma para a página inteira; repetir por item só engordaria a resposta.
    correction_reference: date | None = None
    parsed_query: ParsedQueryOut | None = None
    suggestions: list[SearchSuggestionOut] = Field(default_factory=list)


class UploadResult(BaseModel):
    city: str
    inserted: int
    total_rows: int
