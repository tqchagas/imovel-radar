"""Rotas de sugestão/autocomplete para busca de endereços."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.search import AddressSuggestOut
from app.services.search import suggest_addresses

router = APIRouter(prefix="/search", tags=["busca"])


@router.get("/suggest", response_model=AddressSuggestOut)
def suggest(
    q: str = Query(..., min_length=1, max_length=200),
    city: str | None = Query(None),
    limit: int = Query(8, ge=1, le=20),
    db: Session = Depends(get_db),
) -> AddressSuggestOut:
    """Devolve ruas, endereços com número e CEPs compatíveis para autocomplete."""
    return suggest_addresses(db, q=q, city=city, limit=limit)
