"""Schemas compartilhados para busca estruturada, sugestões e autocomplete."""

from typing import Literal

from pydantic import BaseModel, Field


class ParsedQueryOut(BaseModel):
    """Como o servidor interpretou o texto livre digitado pelo usuário."""

    raw: str | None = None
    street: str | None = None
    street_number: str | None = None
    complement: str | None = None
    postal_code: str | None = None
    used_fallback: Literal["whole_query_as_street", "fuzzy_street"] | None = None
    matched_street: str | None = None


class SearchSuggestionOut(BaseModel):
    """Uma sugestão acionável de rua, endereço exato, CEP ou número vizinho."""

    kind: Literal["street", "address", "postal_code", "nearby_number", "fuzzy_street"]
    label: str
    street: str | None = None
    street_number: str | None = None
    neighborhood: str | None = None
    postal_code: str | None = None
    transaction_count: int = 0


class AddressSuggestOut(BaseModel):
    query: str
    parsed: ParsedQueryOut
    items: list[SearchSuggestionOut] = Field(default_factory=list)
