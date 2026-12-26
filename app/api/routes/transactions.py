from datetime import date
from io import TextIOWrapper

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.domain.address_query import merge_address_filters
from app.domain.monetary_correction import competencia_de
from app.domain.slugs import address_key, street_search_tokens
from app.ingestion.belo_horizonte import CITY as BELO_HORIZONTE_CITY
from app.ingestion.belo_horizonte import parse_stream as parse_belo_horizonte
from app.ingestion.loader import load_transactions
from app.models.transaction import Transaction
from app.schemas.search import ParsedQueryOut, SearchSuggestionOut
from app.schemas.transaction import TransactionList, TransactionOut, UploadResult
from app.services.deflator import carregar_deflator
from app.services.search import (
    apply_transaction_address_filters,
    find_fuzzy_streets,
    find_nearby_number_suggestions,
)

router = APIRouter()

# R$/m² of a row; nullif keeps zero-area rows out of the division.
_PRICE_PER_M2 = Transaction.declared_value / func.nullif(
    Transaction.built_area_acquired, 0
)

SORTS = {
    "date_desc": Transaction.settlement_date.desc(),
    "date_asc": Transaction.settlement_date.asc(),
    "value_desc": Transaction.declared_value.desc(),
    "value_asc": Transaction.declared_value.asc(),
    "m2_desc": _PRICE_PER_M2.desc().nullslast(),
    "m2_asc": _PRICE_PER_M2.asc().nullslast(),
}


@router.get("/transactions", response_model=TransactionList)
def list_transactions(
    city: str | None = None,
    neighborhood: str | None = None,
    q: str | None = None,
    street: str | None = None,
    street_number: str | None = None,
    complement: str | None = None,
    postal_code: str | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
    min_area: float | None = None,
    max_area: float | None = None,
    construction_type: str | None = None,
    occupation_type: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    sort: str = Query("date_desc"),
    limit: int = Query(50, le=200, gt=0),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
) -> TransactionList:
    if sort not in SORTS:
        raise HTTPException(
            status_code=400, detail=f"Unknown sort '{sort}'. Available: {list(SORTS)}"
        )
    base_stmt = select(Transaction)
    if city:
        base_stmt = base_stmt.where(Transaction.city == (address_key(city) or city))
    if neighborhood:
        base_stmt = base_stmt.where(Transaction.neighborhood == neighborhood)
    if min_value is not None:
        base_stmt = base_stmt.where(Transaction.declared_value >= min_value)
    if max_value is not None:
        base_stmt = base_stmt.where(Transaction.declared_value <= max_value)
    if min_area is not None:
        base_stmt = base_stmt.where(Transaction.built_area_acquired >= min_area)
    if max_area is not None:
        base_stmt = base_stmt.where(Transaction.built_area_acquired <= max_area)
    if construction_type:
        base_stmt = base_stmt.where(Transaction.construction_type == construction_type)
    if occupation_type:
        base_stmt = base_stmt.where(Transaction.occupation_type == occupation_type)
    if date_from is not None:
        base_stmt = base_stmt.where(Transaction.settlement_date >= date_from)
    if date_to is not None:
        base_stmt = base_stmt.where(Transaction.settlement_date <= date_to)

    has_address_input = any(
        val and val.strip() for val in (q, street, street_number, complement, postal_code)
    )
    parsed = merge_address_filters(
        q=q,
        street=street,
        street_number=street_number,
        complement=complement,
        postal_code=postal_code,
    )
    stmt = apply_transaction_address_filters(base_stmt, parsed)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0

    used_fallback: str | None = None
    matched_street: str | None = None
    suggestions: list[SearchSuggestionOut] = []

    if total == 0 and has_address_input:
        # 1. Número implícito no final ("Rua Copa 70"): tenta a frase inteira como rua.
        if parsed.number_was_implicit and parsed.raw:
            whole_tokens = street_search_tokens(parsed.raw)
            if whole_tokens:
                whole_stmt = apply_transaction_address_filters(
                    base_stmt,
                    parsed,
                    override_street_tokens=whole_tokens,
                    include_number=False,
                )
                whole_total = (
                    db.scalar(select(func.count()).select_from(whole_stmt.subquery())) or 0
                )
                if whole_total > 0:
                    stmt = whole_stmt
                    total = whole_total
                    used_fallback = "whole_query_as_street"

        # 2. Erro de digitação ou tipo de logradouro trocado ("Av. Contorno" -> "Rua Contorno"):
        # tenta ruas parecidas mantendo o número e demais filtros.
        if total == 0 and parsed.street:
            fuzzy_matches = find_fuzzy_streets(
                db,
                query_street=parsed.street,
                city=city,
                neighborhood=neighborhood,
                limit=5,
            )
            if fuzzy_matches:
                top = fuzzy_matches[0]
                fuzzy_stmt = apply_transaction_address_filters(
                    base_stmt,
                    parsed,
                    override_street_search=top.street_search,
                )
                fuzzy_total = (
                    db.scalar(select(func.count()).select_from(fuzzy_stmt.subquery())) or 0
                )
                if fuzzy_total > 0:
                    stmt = fuzzy_stmt
                    total = fuzzy_total
                    used_fallback = "fuzzy_street"
                    matched_street = top.street
                    suggestions = [
                        SearchSuggestionOut(
                            kind="fuzzy_street",
                            label=m.street,
                            street=m.street,
                            street_number=parsed.street_number,
                            neighborhood=m.neighborhood,
                            transaction_count=m.transaction_count,
                        )
                        for m in fuzzy_matches[1:4]
                    ]
                else:
                    # A rua parecida existe, mas talvez sem o número pedido:
                    # oferece as ruas parecidas como sugestão acionável.
                    suggestions = [
                        SearchSuggestionOut(
                            kind="fuzzy_street",
                            label=m.street,
                            street=m.street,
                            neighborhood=m.neighborhood,
                            transaction_count=m.transaction_count,
                        )
                        for m in fuzzy_matches[:4]
                    ]

        # 3. A rua existe exatamente, mas não há quitação nesse número:
        # sugere a rua inteira e números vizinhos.
        if total == 0 and parsed.street_tokens and parsed.street_number_key:
            nearby = find_nearby_number_suggestions(
                db,
                parsed=parsed,
                city=city,
                neighborhood=neighborhood,
                limit=4,
            )
            if nearby:
                suggestions = nearby

    items = db.scalars(
        # id breaks ties so paging stays stable across requests.
        stmt.order_by(SORTS[sort], Transaction.id.desc()).limit(limit).offset(offset)
    ).all()

    deflator = carregar_deflator(db)
    saida = []
    for item in items:
        out = TransactionOut.model_validate(item)
        # Contrato da planta quitado tarde: o preço é de antes da quitação, e
        # corrigi-lo a partir dela subestimaria o valor de hoje.
        if deflator is not None and not item.late_registration:
            out.declared_value_corrected = deflator.corrigir(
                float(item.declared_value), competencia_de(item.settlement_date)
            )
            area = float(item.built_area_acquired or 0)
            if out.declared_value_corrected is not None and area > 0:
                out.price_per_m2_corrected = out.declared_value_corrected / area
        saida.append(out)

    parsed_out = (
        ParsedQueryOut(
            raw=parsed.raw or None,
            street=parsed.raw if used_fallback == "whole_query_as_street" else parsed.street,
            street_number=(
                None if used_fallback == "whole_query_as_street" else parsed.street_number
            ),
            complement=parsed.complement,
            postal_code=parsed.postal_code,
            used_fallback=used_fallback,
            matched_street=matched_street,
        )
        if has_address_input
        else None
    )

    return TransactionList(
        total=total,
        items=saida,
        correction_reference=deflator.referencia if deflator else None,
        parsed_query=parsed_out,
        suggestions=suggestions,
    )


@router.get("/transactions/{transaction_id}", response_model=TransactionOut)
def get_transaction(transaction_id: int, db: Session = Depends(get_db)) -> Transaction:
    transaction = db.get(Transaction, transaction_id)
    if transaction is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    return transaction


@router.get("/cities", response_model=list[str])
def list_cities(db: Session = Depends(get_db)) -> list[str]:
    return list(db.scalars(select(Transaction.city).distinct()))


@router.get("/neighborhoods", response_model=list[str])
def list_neighborhoods(city: str, db: Session = Depends(get_db)) -> list[str]:
    # A cidade é gravada normalizada ("belo_horizonte"); quem chama manda o nome
    # como se escreve. Sem converter, a lista voltava vazia e todo seletor de
    # bairro da interface nascia sem opção nenhuma.
    stmt = (
        select(Transaction.neighborhood)
        .distinct()
        .where(Transaction.city == address_key(city))
        .order_by(Transaction.neighborhood)
    )
    return list(db.scalars(stmt))


ADAPTERS = {
    BELO_HORIZONTE_CITY: parse_belo_horizonte,
}


@router.post("/upload", response_model=UploadResult, include_in_schema=False)
def upload_itbi_file(
    city: str = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> UploadResult:
    if city not in ADAPTERS:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown city '{city}'. Available: {list(ADAPTERS)}",
        )

    text_file = TextIOWrapper(file.file, encoding="utf-8-sig")
    try:
        records = list(ADAPTERS[city](text_file))
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    inserted = load_transactions(db, records)
    return UploadResult(city=city, inserted=inserted, total_rows=len(records))
