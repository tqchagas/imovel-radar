"""Private operations API for ITBI/QuintoAndar condominium matching."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from threading import Lock
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from app.core.admin_auth import require_admin
from app.db.session import get_db
from app.domain.address_query import parse_address_query
from app.domain.slugs import slugify, street_search_tokens
from app.models.portal_building import PortalBuilding
from app.models.transaction import Transaction
from app.services.condo_sync import sync_condos
from app.services.itbi_condominium_match import match_itbi_condominiums
from app.services.search import (
    apply_transaction_address_filters,
    postal_code_clause,
    text_tokens_clause,
)

logger = logging.getLogger(__name__)
router = APIRouter(
    prefix="/admin/api",
    tags=["admin"],
    dependencies=[Depends(require_admin)],
)
_CONDO_SYNC_LOCK = Lock()


class CondoSyncIn(BaseModel):
    city: str = "belo_horizonte"
    city_slug: str | None = None
    limit: int = Field(default=50, ge=1, le=500)


class MatchChoiceIn(BaseModel):
    building_id: int | None


def _area(value) -> float | None:
    return float(value) if value is not None else None


def _building_out(building: PortalBuilding) -> dict:
    return {
        "id": building.id,
        "source": building.source,
        "external_id": building.external_id,
        "slug": building.slug,
        "url": building.url,
        "city": building.city,
        "street": building.street,
        "street_number": building.street_number,
        "postal_code": building.postal_code,
        "neighborhood": building.neighborhood,
        "latitude": float(building.lat) if building.lat is not None else None,
        "longitude": float(building.lon) if building.lon is not None else None,
        "min_area_m2": _area(building.min_area),
        "max_area_m2": _area(building.max_area),
        "min_bedrooms": building.min_bedrooms,
        "max_bedrooms": building.max_bedrooms,
        "installations": building.installations or [],
        "doorman": building.doorman,
        "source_lastmod": building.source_lastmod.isoformat() if building.source_lastmod else None,
        "updated_at": building.updated_at.isoformat() if building.updated_at else None,
    }


@router.get("/cities")
def admin_cities(db: Session = Depends(get_db)) -> list[str]:
    transaction_cities = select(Transaction.city).distinct()
    building_cities = select(PortalBuilding.city).where(PortalBuilding.source == "quintoandar").distinct()
    return sorted(set(db.scalars(transaction_cities)).union(db.scalars(building_cities)))


@router.get("/overview")
def overview(city: str = "belo_horizonte", db: Session = Depends(get_db)) -> dict:
    counts = dict(
        db.execute(
            select(Transaction.condo_match_status, func.count())
            .where(Transaction.city == city)
            .group_by(Transaction.condo_match_status)
        ).all()
    )
    total_condominiums = db.scalar(
        select(func.count()).select_from(PortalBuilding).where(
            PortalBuilding.city == city,
            PortalBuilding.source == "quintoandar",
        )
    ) or 0
    associated_condominiums = db.scalar(
        select(func.count(func.distinct(Transaction.portal_building_id)))
        .join(PortalBuilding, PortalBuilding.id == Transaction.portal_building_id)
        .where(
            Transaction.city == city,
            PortalBuilding.source == "quintoandar",
        )
    ) or 0
    return {
        "city": city,
        "condominiums": total_condominiums,
        "associated_condominiums": associated_condominiums,
        "unassociated_condominiums": total_condominiums - associated_condominiums,
        "transactions": db.scalar(
            select(func.count()).select_from(Transaction).where(Transaction.city == city)
        ) or 0,
        "matches": counts,
        "last_match_at": db.scalar(
            select(func.max(Transaction.condo_match_updated_at)).where(
                Transaction.city == city
            )
        ),
    }


def _association_counts(city: str):
    return (
        select(
            Transaction.portal_building_id.label("building_id"),
            func.count(Transaction.id).label("associated_transactions"),
            func.sum(case((Transaction.condo_match_status == "matched", 1), else_=0)).label("automatic_matches"),
            func.sum(case((Transaction.condo_match_status == "matched_manual", 1), else_=0)).label("manual_matches"),
            func.max(Transaction.condo_match_updated_at).label("last_match_at"),
        )
        .where(
            Transaction.city == city,
            Transaction.portal_building_id.is_not(None),
        )
        .group_by(Transaction.portal_building_id)
        .subquery()
    )


@router.get("/condominiums")
def list_condominiums(
    city: str = "belo_horizonte",
    q: str = "",
    association: Literal["all", "associated", "unassociated"] = "all",
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> dict:
    associations = _association_counts(city)
    stmt = (
        select(
            PortalBuilding,
            func.coalesce(associations.c.associated_transactions, 0),
            func.coalesce(associations.c.automatic_matches, 0),
            func.coalesce(associations.c.manual_matches, 0),
            associations.c.last_match_at,
        )
        .outerjoin(associations, associations.c.building_id == PortalBuilding.id)
        .where(PortalBuilding.city == city, PortalBuilding.source == "quintoandar")
    )
    if q.strip():
        raw_q = q.strip()
        pattern = f"%{raw_q}%"
        parsed = parse_address_query(raw_q)

        def _building_number_clause(num_key: str):
            return or_(
                PortalBuilding.number_key == num_key,
                func.replace(PortalBuilding.number_key, "_", "") == num_key,
                func.lower(func.trim(PortalBuilding.street_number)) == num_key,
            )

        if parsed.street_tokens and parsed.street_number_key:
            street_clause = text_tokens_clause(
                PortalBuilding.street_key,
                parsed.street_tokens,
                sep="_",
                include_variants=True,
            )
            split_match = and_(street_clause, _building_number_clause(parsed.street_number_key))
            if parsed.postal_code_digits:
                split_match = and_(
                    split_match,
                    postal_code_clause(PortalBuilding.postal_code, parsed.postal_code_digits),
                )
            if parsed.number_was_implicit:
                whole_clause = text_tokens_clause(
                    PortalBuilding.street_key,
                    street_search_tokens(raw_q),
                    sep="_",
                    include_variants=True,
                )
                stmt = stmt.where(
                    or_(split_match, whole_clause) if whole_clause is not None else split_match
                )
            else:
                stmt = stmt.where(split_match)
        elif parsed.postal_code_digits and not parsed.street_tokens and not parsed.street_number_key:
            stmt = stmt.where(
                or_(
                    postal_code_clause(PortalBuilding.postal_code, parsed.postal_code_digits),
                    PortalBuilding.external_id.ilike(pattern),
                )
            )
        elif parsed.street_tokens:
            street_clause = text_tokens_clause(
                PortalBuilding.street_key,
                parsed.street_tokens,
                sep="_",
                include_variants=True,
            )
            candidates = [
                PortalBuilding.street.ilike(pattern),
                PortalBuilding.neighborhood.ilike(pattern),
                PortalBuilding.postal_code.ilike(pattern),
                PortalBuilding.external_id.ilike(pattern),
            ]
            if street_clause is not None:
                candidates.insert(0, street_clause)
            matched = or_(*candidates)
            if parsed.postal_code_digits:
                matched = and_(
                    matched,
                    postal_code_clause(PortalBuilding.postal_code, parsed.postal_code_digits),
                )
            stmt = stmt.where(matched)
        elif parsed.street_number_key:
            stmt = stmt.where(
                or_(
                    _building_number_clause(parsed.street_number_key),
                    PortalBuilding.street_number.ilike(pattern),
                    PortalBuilding.postal_code.ilike(pattern),
                    PortalBuilding.external_id.ilike(pattern),
                )
            )
        else:
            stmt = stmt.where(
                or_(
                    PortalBuilding.street.ilike(pattern),
                    PortalBuilding.street_number.ilike(pattern),
                    PortalBuilding.neighborhood.ilike(pattern),
                    PortalBuilding.postal_code.ilike(pattern),
                    PortalBuilding.external_id.ilike(pattern),
                )
            )
    if association == "associated":
        stmt = stmt.where(associations.c.building_id.is_not(None))
    elif association == "unassociated":
        stmt = stmt.where(associations.c.building_id.is_(None))

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(
        stmt.order_by(
            PortalBuilding.neighborhood,
            PortalBuilding.street,
            PortalBuilding.street_number,
            PortalBuilding.id,
        )
        .limit(limit)
        .offset(offset)
    ).all()
    items = []
    for building, linked_count, automatic, manual, last_match_at in rows:
        item = _building_out(building)
        item.update(
            associated_transactions=int(linked_count),
            automatic_matches=int(automatic),
            manual_matches=int(manual),
            last_match_at=last_match_at.isoformat() if last_match_at else None,
        )
        items.append(item)
    return {"total": total, "items": items, "limit": limit, "offset": offset}


@router.get("/condominiums/{building_id}")
def condominium_detail(
    building_id: int,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> dict:
    building = db.scalar(
        select(PortalBuilding).where(
            PortalBuilding.id == building_id,
            PortalBuilding.source == "quintoandar",
        )
    )
    if building is None:
        raise HTTPException(status_code=404, detail="condomínio não encontrado")

    transaction_stmt = select(Transaction).where(
        Transaction.city == building.city,
        Transaction.portal_building_id == building.id,
    )
    total = db.scalar(
        select(func.count()).select_from(transaction_stmt.subquery())
    ) or 0
    transactions = db.scalars(
        transaction_stmt.order_by(
            Transaction.settlement_date.desc(), Transaction.id.desc()
        )
        .limit(limit)
        .offset(offset)
    ).all()
    return {
        "building": _building_out(building),
        "associated_transactions": [
            {
                "id": row.id,
                "raw_address": row.raw_address,
                "street": row.street,
                "street_number": row.street_number,
                "complement": row.complement,
                "postal_code": row.postal_code,
                "neighborhood": row.neighborhood,
                "settlement_date": row.settlement_date.isoformat(),
                "declared_value": float(row.declared_value),
                "built_area_acquired_m2": _area(row.built_area_acquired),
                "acquired_area_total_m2": _area(row.acquired_area_total),
                "status": row.condo_match_status,
                "score": row.condo_match_score,
                "evidence": row.condo_match_evidence or [],
                "updated_at": row.condo_match_updated_at.isoformat() if row.condo_match_updated_at else None,
            }
            for row in transactions
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.post("/condominiums/sync")
def sync_condominiums(payload: CondoSyncIn, db: Session = Depends(get_db)) -> dict:
    if not _CONDO_SYNC_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="coleta de condomínios já está em andamento")
    try:
        city_slug = payload.city_slug or slugify(payload.city.replace("_", " "))
        result = sync_condos(
            db,
            city=payload.city,
            city_slug=city_slug,
            limit=payload.limit,
            progress=lambda message: logger.info(message),
        )
        result["itbi_association"] = match_itbi_condominiums(db, city=payload.city)
        return result
    finally:
        _CONDO_SYNC_LOCK.release()


@router.post("/itbi/match")
def match_itbi(city: str = "belo_horizonte", db: Session = Depends(get_db)) -> dict:
    return match_itbi_condominiums(db, city=city)


@router.get("/itbi/matches")
def list_matches(
    city: str = "belo_horizonte",
    status: str = "ambiguous",
    q: str = "",
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> dict:
    stmt = select(Transaction).where(Transaction.city == city)
    if status != "all":
        stmt = stmt.where(Transaction.condo_match_status == status)
    if q.strip():
        raw_q = q.strip()
        pattern = f"%{raw_q}%"
        parsed = parse_address_query(raw_q)
        if parsed.street_number_key or parsed.complement_tokens or parsed.postal_code_digits:
            structured = apply_transaction_address_filters(
                select(Transaction.id), parsed
            ).whereclause
            if parsed.number_was_implicit and structured is not None:
                whole_clause = text_tokens_clause(
                    Transaction.street_search, street_search_tokens(raw_q)
                )
                stmt = stmt.where(
                    or_(structured, whole_clause) if whole_clause is not None else structured
                )
            elif structured is not None:
                stmt = stmt.where(structured)
        else:
            street_clause = text_tokens_clause(Transaction.street_search, parsed.street_tokens)
            clauses = [
                Transaction.neighborhood.ilike(pattern),
                Transaction.raw_address.ilike(pattern),
            ]
            if street_clause is not None:
                clauses.insert(0, street_clause)
            stmt = stmt.where(or_(*clauses))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(Transaction.id.desc()).limit(limit).offset(offset)
    ).all()
    building_ids = {
        candidate_id
        for row in rows
        for candidate_id in (row.condo_match_candidates or [])
        if isinstance(candidate_id, int)
    }
    building_ids.update(row.portal_building_id for row in rows if row.portal_building_id)
    buildings = {
        item.id: item
        for item in db.scalars(
            select(PortalBuilding).where(
                PortalBuilding.id.in_(building_ids or {-1}),
                PortalBuilding.city == city,
                PortalBuilding.source == "quintoandar",
            )
        )
    }

    items = []
    for row in rows:
        ids = row.condo_match_candidates or []
        if row.portal_building_id and row.portal_building_id not in ids:
            ids = [*ids, row.portal_building_id]
        items.append(
            {
                "id": row.id,
                "raw_address": row.raw_address,
                "street": row.street,
                "street_number": row.street_number,
                "complement": row.complement,
                "postal_code": row.postal_code,
                "neighborhood": row.neighborhood,
                "settlement_date": row.settlement_date.isoformat(),
                "declared_value": float(row.declared_value),
                "built_area_acquired_m2": _area(row.built_area_acquired),
                "acquired_area_total_m2": _area(row.acquired_area_total),
                "status": row.condo_match_status,
                "score": row.condo_match_score,
                "evidence": row.condo_match_evidence or [],
                "selected_building_id": row.portal_building_id,
                "candidates": [
                    _building_out(buildings[candidate_id])
                    for candidate_id in ids
                    if candidate_id in buildings
                ],
            }
        )
    return {"total": total, "items": items, "limit": limit, "offset": offset}


@router.post("/itbi/transactions/{transaction_id}/match")
def choose_match(
    transaction_id: int,
    payload: MatchChoiceIn,
    db: Session = Depends(get_db),
) -> dict:
    row = db.get(Transaction, transaction_id)
    if row is None:
        raise HTTPException(status_code=404, detail="transação ITBI não encontrada")
    candidate_ids = set(row.condo_match_candidates or [])
    if row.portal_building_id:
        candidate_ids.add(row.portal_building_id)

    if payload.building_id is None:
        row.portal_building_id = None
        row.condo_match_status = "rejected"
        row.condo_match_score = None
        row.condo_match_evidence = ["manual_rejection"]
    else:
        if payload.building_id not in candidate_ids:
            raise HTTPException(status_code=400, detail="prédio não está entre os candidatos deste ITBI")
        building = db.get(PortalBuilding, payload.building_id)
        if building is None or building.city != row.city or building.source != "quintoandar":
            raise HTTPException(status_code=400, detail="prédio incompatível com a cidade desta transação")
        row.portal_building_id = building.id
        row.condo_match_status = "matched_manual"
        row.condo_match_score = 100
        row.condo_match_evidence = ["manual_selection"]

    row.condo_match_updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.commit()
    return {"id": row.id, "status": row.condo_match_status, "building_id": row.portal_building_id}
