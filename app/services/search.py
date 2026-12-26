"""Serviço compartilhado de busca de endereços, fallback fuzzy e autocomplete.

Mantém SQL compatível com PostgreSQL 16 (aproveitando índices GIN `pg_trgm` e
B-tree em `street_number_key`/`postal_code`) e SQLite (usado na suíte de testes).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Sequence

from sqlalchemy import ColumnElement, Select, and_, func, or_, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.domain.address_query import ParsedAddressQuery, parse_address_query
from app.domain.slugs import (
    STREET_TOKEN_VARIANTS,
    address_key,
    format_postal_code,
    street_search_tokens,
    strip_street_type,
)
from app.models.transaction import Transaction
from app.schemas.search import AddressSuggestOut, ParsedQueryOut, SearchSuggestionOut

FUZZY_MIN_SCORE = 0.68
FUZZY_MIN_TOKEN_SCORE = 0.55
_DIGITS_PREFIX_RE = re.compile(r"^(\d+)")


@dataclass(frozen=True)
class FuzzyStreetMatch:
    street_search: str
    street: str
    neighborhood: str | None
    transaction_count: int
    score: float


def _single_token_clause(
    column,
    token: str,
    *,
    sep: str,
    exact_word: bool,
    word_prefix: bool,
) -> ColumnElement[bool]:
    if sep == "_":
        esc = "\\"
        if exact_word:
            return or_(
                column == token,
                column.like(f"{token}\\_%", escape=esc),
                column.like(f"%\\_{token}", escape=esc),
                column.like(f"%\\_{token}\\_%", escape=esc),
            )
        if word_prefix:
            return or_(
                column.like(f"{token}%", escape=esc),
                column.like(f"%\\_{token}%", escape=esc),
            )
        return column.like(f"%{token}%", escape=esc)

    if exact_word:
        return or_(
            column == token,
            column.like(f"{token} %"),
            column.like(f"% {token}"),
            column.like(f"% {token} %"),
        )
    if word_prefix:
        return or_(
            column.like(f"{token}%"),
            column.like(f"% {token}%"),
        )
    return column.like(f"%{token}%")


def text_tokens_clause(
    column,
    tokens: Sequence[str],
    *,
    sep: str = " ",
    include_variants: bool = False,
    prefix_last_token: bool = False,
) -> ColumnElement[bool] | None:
    """Cláusula AND por token com proteção para tokens curtos (ex.: "RUA A").

    Tokens com 1–2 caracteres usam fronteira de palavra quando há mais de um
    token na busca, evitando que "RUA A" case com "RUA B" por causa do "a" de
    "rua". Em autocomplete (`prefix_last_token=True`), o último token permite
    casamento por prefixo de palavra.
    """
    if not tokens:
        return None

    clauses: list[ColumnElement[bool]] = []
    last_index = len(tokens) - 1
    multi = len(tokens) > 1

    for idx, token in enumerate(tokens):
        variants = STREET_TOKEN_VARIANTS.get(token, (token,)) if include_variants else (token,)
        is_last = idx == last_index
        if len(token) <= 2:
            if prefix_last_token and is_last:
                exact_word, word_prefix = False, True
            elif multi:
                exact_word, word_prefix = True, False
            else:
                exact_word, word_prefix = False, True
        else:
            exact_word, word_prefix = False, False

        variant_clauses = [
            _single_token_clause(
                column, variant, sep=sep, exact_word=exact_word, word_prefix=word_prefix
            )
            for variant in variants
        ]
        clauses.append(or_(*variant_clauses) if len(variant_clauses) > 1 else variant_clauses[0])

    return and_(*clauses)


def postal_code_clause(column, digits: str) -> ColumnElement[bool]:
    formatted = format_postal_code(digits)
    if formatted:
        return or_(column == formatted, column == digits)
    return column == digits


def apply_transaction_address_filters(
    stmt: Select,
    parsed: ParsedAddressQuery,
    *,
    override_street_tokens: Sequence[str] | None = None,
    override_street_search: str | None = None,
    include_number: bool = True,
) -> Select:
    """Aplica rua, número, complemento e CEP normalizados sobre `Transaction`."""
    if override_street_search is not None:
        stmt = stmt.where(Transaction.street_search == override_street_search)
    else:
        tokens = override_street_tokens if override_street_tokens is not None else parsed.street_tokens
        clause = text_tokens_clause(Transaction.street_search, tokens)
        if clause is not None:
            stmt = stmt.where(clause)

    if include_number and parsed.street_number_key:
        stmt = stmt.where(Transaction.street_number_key == parsed.street_number_key)

    if parsed.complement_tokens:
        comp_clause = text_tokens_clause(Transaction.complement_search, parsed.complement_tokens)
        if comp_clause is not None:
            stmt = stmt.where(comp_clause)

    if parsed.postal_code_digits:
        stmt = stmt.where(postal_code_clause(Transaction.postal_code, parsed.postal_code_digits))

    return stmt


def _trigrams(value: str) -> set[str]:
    padded = f"  {value} "
    return {padded[i : i + 3] for i in range(max(0, len(padded) - 2))}


def _trigram_dice(a: str, b: str) -> float:
    ta, tb = _trigrams(a), _trigrams(b)
    if not ta or not tb:
        return 0.0
    return (2.0 * len(ta & tb)) / (len(ta) + len(tb))


def street_similarity_score(query_street: str, candidate_street_search: str) -> float:
    """Similaridade entre nomes de rua sem inflação pelo prefixo (`rua`/`avenida`)."""
    q_core = strip_street_type(query_street)
    c_core = strip_street_type(candidate_street_search)
    if not q_core or not c_core or len(q_core) < 4:
        return 0.0
    if q_core == c_core:
        return 1.0

    q_tokens = q_core.split()
    c_tokens = c_core.split()

    token_scores: list[float] = []
    for qt in q_tokens:
        best = 0.0
        for ct in c_tokens:
            if qt == ct:
                best = 1.0
                break
            seq = SequenceMatcher(None, qt, ct).ratio()
            tri = _trigram_dice(qt, ct)
            score = 0.65 * seq + 0.35 * tri
            if ct.startswith(qt) and len(qt) >= 3:
                score = max(score, 0.85)
            if score > best:
                best = score
        token_scores.append(best)

    if not token_scores or min(token_scores) < FUZZY_MIN_TOKEN_SCORE:
        return 0.0

    avg_token = sum(token_scores) / len(token_scores)
    whole_seq = SequenceMatcher(None, q_core, c_core).ratio()
    whole_tri = _trigram_dice(q_core, c_core)
    whole_score = 0.6 * whole_seq + 0.4 * whole_tri

    # Dá peso principal ao casamento por token (permite buscar só o sobrenome da rua)
    # e usa a frase inteira para desempatar e evitar ruído.
    return 0.75 * avg_token + 0.25 * whole_score


def _pg_trgm_candidate_street_searches(
    db: Session,
    *,
    city: str | None,
    query_core: str,
    limit: int = 40,
) -> list[str] | None:
    bind = db.get_bind()
    if bind is None or bind.dialect.name != "postgresql":
        return None
    try:
        with db.begin_nested():
            params: dict[str, object] = {"q": query_core, "lim": limit}
            city_sql = "AND city = :city" if city else ""
            if city:
                params["city"] = address_key(city)
            rows = db.execute(
                text(
                    "SELECT street_search "
                    "FROM ("
                    "  SELECT DISTINCT street_search "
                    "  FROM transactions "
                    f" WHERE street_search IS NOT NULL {city_sql} "
                    "    AND (street_search % :q OR word_similarity(:q, street_search) >= 0.35)"
                    ") sub "
                    "ORDER BY GREATEST(similarity(street_search, :q), word_similarity(:q, street_search)) DESC "
                    "LIMIT :lim"
                ),
                params,
            ).all()
            return [row[0] for row in rows if row[0]]
    except SQLAlchemyError:
        return None


def find_fuzzy_streets(
    db: Session,
    *,
    query_street: str,
    city: str | None = None,
    neighborhood: str | None = None,
    limit: int = 5,
    min_score: float = FUZZY_MIN_SCORE,
) -> list[FuzzyStreetMatch]:
    """Encontra ruas parecidas quando a busca exata por tokens retorna zero."""
    q_core = strip_street_type(query_street)
    if len(q_core) < 4:
        return []

    city_norm = address_key(city) if city else None
    pg_candidates = (
        _pg_trgm_candidate_street_searches(db, city=city_norm, query_core=q_core)
        if not neighborhood
        else None
    )

    stmt = (
        select(
            Transaction.street_search,
            func.min(Transaction.street).label("street"),
            func.min(Transaction.neighborhood).label("neighborhood"),
            func.count(Transaction.id).label("tx_count"),
        )
        .where(Transaction.street_search.is_not(None))
        .group_by(Transaction.street_search)
    )
    if city_norm:
        stmt = stmt.where(Transaction.city == city_norm)
    if neighborhood:
        stmt = stmt.where(Transaction.neighborhood == neighborhood)
    if pg_candidates is not None:
        if not pg_candidates:
            return []
        stmt = stmt.where(Transaction.street_search.in_(pg_candidates))

    scored: list[FuzzyStreetMatch] = []
    for street_search, street_display, neigh, tx_count in db.execute(stmt).all():
        score = street_similarity_score(query_street, street_search)
        if score >= min_score:
            scored.append(
                FuzzyStreetMatch(
                    street_search=street_search,
                    street=street_display,
                    neighborhood=neigh,
                    transaction_count=int(tx_count),
                    score=score,
                )
            )

    scored.sort(key=lambda item: (round(item.score, 4), item.transaction_count), reverse=True)
    return scored[:limit]


def _numeric_prefix(value: str | None) -> int | None:
    if not value:
        return None
    match = _DIGITS_PREFIX_RE.match(value)
    return int(match.group(1)) if match else None


def find_nearby_number_suggestions(
    db: Session,
    *,
    parsed: ParsedAddressQuery,
    city: str | None = None,
    neighborhood: str | None = None,
    limit: int = 4,
) -> list[SearchSuggestionOut]:
    """Quando a rua existe mas o número pedido não tem ITBI, sugere a rua e vizinhos."""
    if not parsed.street_tokens or not parsed.street_number_key:
        return []

    street_clause = text_tokens_clause(Transaction.street_search, parsed.street_tokens)
    if street_clause is None:
        return []

    base = select(
        Transaction.street,
        Transaction.street_number,
        Transaction.street_number_key,
        func.min(Transaction.neighborhood).label("neighborhood"),
        func.count(Transaction.id).label("tx_count"),
    ).where(street_clause)
    if city:
        base = base.where(Transaction.city == address_key(city))
    if neighborhood:
        base = base.where(Transaction.neighborhood == neighborhood)

    rows = db.execute(
        base.group_by(
            Transaction.street,
            Transaction.street_number,
            Transaction.street_number_key,
        )
    ).all()
    if not rows:
        return []

    # Agrupa total por rua para oferecer "ver a rua inteira" primeiro.
    street_totals: dict[str, tuple[int, str | None]] = {}
    for street_display, _num, _num_key, neigh, count in rows:
        prev_count, prev_neigh = street_totals.get(street_display, (0, neigh))
        street_totals[street_display] = (prev_count + int(count), prev_neigh or neigh)

    top_street, (top_total, top_neigh) = max(
        street_totals.items(), key=lambda item: item[1][0]
    )
    suggestions: list[SearchSuggestionOut] = [
        SearchSuggestionOut(
            kind="street",
            label=top_street,
            street=top_street,
            street_number=None,
            neighborhood=top_neigh,
            transaction_count=top_total,
        )
    ]

    target_int = _numeric_prefix(parsed.street_number_key)
    numbered = [
        (street_display, num, num_key, neigh, int(count))
        for street_display, num, num_key, neigh, count in rows
        if num and num_key and num_key != parsed.street_number_key
    ]
    if target_int is not None:
        numbered.sort(
            key=lambda item: (
                abs((_numeric_prefix(item[2]) or 10**9) - target_int),
                -item[4],
            )
        )
    else:
        numbered.sort(key=lambda item: -item[4])

    for street_display, num, _num_key, neigh, count in numbered[:limit]:
        suggestions.append(
            SearchSuggestionOut(
                kind="nearby_number",
                label=f"{street_display}, {num}",
                street=street_display,
                street_number=num,
                neighborhood=neigh,
                transaction_count=count,
            )
        )

    return suggestions


def suggest_addresses(
    db: Session,
    *,
    q: str,
    city: str | None = None,
    limit: int = 8,
) -> AddressSuggestOut:
    """Autocomplete leve sobre ruas, endereços com número e CEPs presentes no ITBI."""
    raw = (q or "").strip()
    parsed = parse_address_query(raw)
    parsed_out = ParsedQueryOut(
        raw=parsed.raw or None,
        street=parsed.street,
        street_number=parsed.street_number,
        complement=parsed.complement,
        postal_code=parsed.postal_code,
    )
    if len(raw) < 2:
        return AddressSuggestOut(query=raw, parsed=parsed_out, items=[])

    city_norm = address_key(city) if city else None
    items: list[SearchSuggestionOut] = []

    # Caso 1: usuário está digitando um CEP (5+ dígitos sem texto de rua).
    digits_only = re.sub(r"\D+", "", raw)
    if not parsed.street_tokens and len(digits_only) >= 5 and re.fullmatch(r"[\d.\-\s]+", raw):
        cep_prefix = (
            f"{digits_only[:5]}-{digits_only[5:]}" if len(digits_only) > 5 else digits_only
        )
        stmt = (
            select(
                Transaction.postal_code,
                func.min(Transaction.street).label("street"),
                func.min(Transaction.neighborhood).label("neighborhood"),
                func.count(Transaction.id).label("tx_count"),
            )
            .where(
                Transaction.postal_code.is_not(None),
                or_(
                    Transaction.postal_code.like(f"{cep_prefix}%"),
                    Transaction.postal_code.like(f"{digits_only}%"),
                ),
            )
            .group_by(Transaction.postal_code)
            .order_by(func.count(Transaction.id).desc())
            .limit(limit)
        )
        if city_norm:
            stmt = stmt.where(Transaction.city == city_norm)
        for cep, street_display, neigh, count in db.execute(stmt).all():
            items.append(
                SearchSuggestionOut(
                    kind="postal_code",
                    label=f"{cep} · {street_display}" if street_display else str(cep),
                    street=street_display,
                    neighborhood=neigh,
                    postal_code=cep,
                    transaction_count=int(count),
                )
            )
        return AddressSuggestOut(query=raw, parsed=parsed_out, items=items)

    # Caso 2: usuário digitou rua + número ("Rua XYZ numero 12", "Rua XYZ, 123", "Rua XYZ 12").
    if parsed.street_tokens and parsed.street_number_key:
        street_clause = text_tokens_clause(Transaction.street_search, parsed.street_tokens)
        if street_clause is not None:
            num_key = parsed.street_number_key
            addr_stmt = (
                select(
                    Transaction.street,
                    Transaction.street_number,
                    Transaction.street_number_key,
                    func.min(Transaction.neighborhood).label("neighborhood"),
                    func.min(Transaction.postal_code).label("postal_code"),
                    func.count(Transaction.id).label("tx_count"),
                )
                .where(
                    street_clause,
                    Transaction.street_number_key.is_not(None),
                    Transaction.street_number_key.like(f"{num_key}%"),
                )
                .group_by(
                    Transaction.street,
                    Transaction.street_number,
                    Transaction.street_number_key,
                )
                .order_by(
                    (Transaction.street_number_key == num_key).desc(),
                    func.count(Transaction.id).desc(),
                )
                .limit(max(1, limit - 1))
            )
            if city_norm:
                addr_stmt = addr_stmt.where(Transaction.city == city_norm)

            for street_display, num, _nk, neigh, cep, count in db.execute(addr_stmt).all():
                items.append(
                    SearchSuggestionOut(
                        kind="address",
                        label=f"{street_display}, {num}",
                        street=street_display,
                        street_number=num,
                        neighborhood=neigh,
                        postal_code=cep,
                        transaction_count=int(count),
                    )
                )

            # Também oferece a rua inteira como alternativa (ou se o número ainda não existe).
            if len(items) < limit:
                street_stmt = (
                    select(
                        Transaction.street,
                        func.min(Transaction.neighborhood).label("neighborhood"),
                        func.count(Transaction.id).label("tx_count"),
                    )
                    .where(street_clause)
                    .group_by(Transaction.street)
                    .order_by(func.count(Transaction.id).desc())
                    .limit(limit - len(items))
                )
                if city_norm:
                    street_stmt = street_stmt.where(Transaction.city == city_norm)
                for street_display, neigh, count in db.execute(street_stmt).all():
                    items.append(
                        SearchSuggestionOut(
                            kind="street",
                            label=street_display,
                            street=street_display,
                            street_number=None,
                            neighborhood=neigh,
                            transaction_count=int(count),
                        )
                    )

        # Fallback: caso o número fosse implícito ("Rua Copa 70") e não achou nada.
        if not items and parsed.number_was_implicit:
            whole_tokens = street_search_tokens(raw)
            whole_clause = text_tokens_clause(
                Transaction.street_search, whole_tokens, prefix_last_token=True
            )
            if whole_clause is not None:
                stmt = (
                    select(
                        Transaction.street,
                        func.min(Transaction.neighborhood).label("neighborhood"),
                        func.count(Transaction.id).label("tx_count"),
                    )
                    .where(whole_clause)
                    .group_by(Transaction.street)
                    .order_by(func.count(Transaction.id).desc())
                    .limit(limit)
                )
                if city_norm:
                    stmt = stmt.where(Transaction.city == city_norm)
                for street_display, neigh, count in db.execute(stmt).all():
                    items.append(
                        SearchSuggestionOut(
                            kind="street",
                            label=street_display,
                            street=street_display,
                            neighborhood=neigh,
                            transaction_count=int(count),
                        )
                    )

        return AddressSuggestOut(query=raw, parsed=parsed_out, items=items[:limit])

    # Caso 3: rua sem número (prefixo de digitação + fallback fuzzy).
    if parsed.street_tokens:
        street_clause = text_tokens_clause(
            Transaction.street_search, parsed.street_tokens, prefix_last_token=True
        )
        if street_clause is not None:
            stmt = (
                select(
                    Transaction.street,
                    Transaction.street_search,
                    func.min(Transaction.neighborhood).label("neighborhood"),
                    func.count(Transaction.id).label("tx_count"),
                )
                .where(street_clause)
                .group_by(Transaction.street, Transaction.street_search)
                .order_by(func.count(Transaction.id).desc())
                .limit(limit * 3)
            )
            if city_norm:
                stmt = stmt.where(Transaction.city == city_norm)
            rows = db.execute(stmt).all()

            needle = parsed.street_search or ""
            needle_core = strip_street_type(needle)

            def _rank(row) -> tuple[int, int, int]:
                _street, s_search, _neigh, count = row
                s_core = strip_street_type(s_search)
                exact = int(s_search == needle or s_core == needle_core)
                starts = int(
                    (needle and s_search.startswith(needle))
                    or (needle_core and s_core.startswith(needle_core))
                )
                return (exact, starts, int(count))

            rows_sorted = sorted(rows, key=_rank, reverse=True)[:limit]
            for street_display, _s_search, neigh, count in rows_sorted:
                items.append(
                    SearchSuggestionOut(
                        kind="street",
                        label=street_display,
                        street=street_display,
                        neighborhood=neigh,
                        transaction_count=int(count),
                    )
                )

        if not items and parsed.street:
            for match in find_fuzzy_streets(
                db, query_street=parsed.street, city=city_norm, limit=limit
            ):
                items.append(
                    SearchSuggestionOut(
                        kind="fuzzy_street",
                        label=match.street,
                        street=match.street,
                        neighborhood=match.neighborhood,
                        transaction_count=match.transaction_count,
                    )
                )

    return AddressSuggestOut(query=raw, parsed=parsed_out, items=items)
