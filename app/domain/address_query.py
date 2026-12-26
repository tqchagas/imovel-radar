"""Parser único de consultas de endereço em português brasileiro.

Transforma texto livre digitado ou colado pelo usuário em componentes estruturados
(rua, número, complemento, CEP e bairro opcional), tratando variações comuns:

- "Rua XYZ numero 123" / "Rua XYZ número 123" / "Rua XYZ nº 123" / "Rua XYZ #123"
- "RUA XHSAF, 123" / "RUA FSA 123" / "Rua XYZ, 123A" / "Rua XYZ 123 B"
- "Rua XYZ, 123 - Apto 402" / "Rua XYZ nº 123 ap 402 bloco 2"
- "Rua Antônio de Albuquerque, 512 - Savassi, Belo Horizonte - MG, 30112-010"
- "30140-000" / "30140000"
- "Rua 21 de Abril" e "Rua 13" (protege números que pertencem ao nome da rua)
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from app.domain.complement import (
    complement_search_text,
    complement_search_tokens,
    normalize_complement,
)
from app.domain.slugs import (
    STREET_TYPE_CANONICAL,
    STREET_TYPE_CANONICAL_VALUES,
    format_postal_code,
    postal_code_digits,
    street_number_key,
    street_search_text,
    street_search_tokens,
)

# Prefixos que, se forem o único conteúdo antes de um dígito separado só por
# espaço, indicam que o número faz parte do nome do logradouro ("Rua 13",
# "BR 040", "Avenida 1") e não o número do imóvel.
_BARE_STREET_PREFIXES = (
    frozenset(STREET_TYPE_CANONICAL)
    | STREET_TYPE_CANONICAL_VALUES
    | {
        "via",
        "anel",
        "trevo",
        "quadra",
        "qd",
        "lote",
        "lt",
        "br",
        "mg",
        "sp",
        "rj",
        "km",
        "rodovia",
        "estrada",
        "rua",
        "avenida",
        "praca",
        "alameda",
        "travessa",
        "beco",
        "largo",
        "viaduto",
        "viela",
        "passagem",
        "servidao",
        "conjunto",
        "jardim",
    }
)

_BRAZIL_UFS = (
    "AC|AL|AP|AM|BA|CE|DF|ES|GO|MA|MT|MS|MG|PA|PB|PR|PE|PI|RJ|RN|RS|RO|RR|SC|SP|SE|TO"
)

_CEP_RE = re.compile(
    r"(?:^|(?<=[\s,;/-]))(?:cep\s*[:.]?\s*)?(\d{2}\.?\d{3}-?\d{3})(?=$|[\s,;/-])",
    re.IGNORECASE,
)

_TRAILING_COUNTRY_RE = re.compile(r"(?:[,\s-]+(?:brasil|brazil))\s*$", re.IGNORECASE)
_TRAILING_UF_RE = re.compile(
    rf"(?:,\s*belo\s+horizonte|\s+-\s+belo\s+horizonte)?\s*(?:[-/,]\s*(?:{_BRAZIL_UFS}))\s*$",
    re.IGNORECASE,
)
_TRAILING_BH_RE = re.compile(r"(?:[,\s-]+belo\s+horizonte)\s*$", re.IGNORECASE)

# Palavras-chave inequívocas de complemento (unidade). "casa" só conta depois
# de um separador/número para não conflitar com "Rua Casa".
_COMPLEMENT_KEYWORDS = (
    r"apartamento|apto\.?|apt\.?|ap\.?"
    r"|bloco|bl\.?|torre|sala|sl\.?|loja|lj\.?"
    r"|cobertura|cob\.?|garagem|vaga|andar|sobreloja|subsolo|fundos|kitnet|studio|flat"
)
_PURE_COMPLEMENT_RE = re.compile(
    rf"^(?:{_COMPLEMENT_KEYWORDS})(?=\s|\d|$).*$",
    re.IGNORECASE,
)
_SEGMENT_COMPLEMENT_RE = re.compile(
    rf"^(?:{_COMPLEMENT_KEYWORDS}|casa|cs\.?)(?=\s|\d|$).*$",
    re.IGNORECASE,
)
_INLINE_COMPLEMENT_RE = re.compile(
    rf"(?:^|[\s,;/]+)(?P<comp>(?:{_COMPLEMENT_KEYWORDS})(?=\s|\d|$).*)$",
    re.IGNORECASE,
)

_PURE_NUMBER_RE = re.compile(
    r"^(?:(?:n[uú]mero|num\.?|n[º°]\.?|n\.|no\.|#)\s*[:=-]?\s*)?"
    r"(?P<num>\d+(?:\s*-?\s*[A-Za-z])?)$",
    re.IGNORECASE,
)

# Marcadores explícitos de número: "numero 123", "nº 123", "n. 123", "num 123", "#123".
_EXPLICIT_NUMBER_RE = re.compile(
    r"^(?P<street>.+?)(?:[,\s]+)"
    r"(?P<marker>n[uú]mero|num\.?|n[º°]\.?|n\.|no\.|#)\s*[:=-]?\s*"
    r"(?P<num>\d+(?:-?[A-Za-z]\b|\s+[A-Za-z](?=\s*(?:$|[,;/-])))?)"
    r"(?:\s*(?:[,;/-]\s*|\s+)(?P<tail>.*))?$",
    re.IGNORECASE,
)

# Marcador curto "n" sem ponto/símbolo ("Rua XYZ n 123"), tratado à parte para
# não confundir com "Rua N 123".
_SHORT_N_NUMBER_RE = re.compile(
    r"^(?P<street>.+?)(?:[,\s]+)n\s*[:=-]?\s*"
    r"(?P<num>\d+(?:-?[A-Za-z]\b|\s+[A-Za-z](?=\s*(?:$|[,;/-])))?)"
    r"(?:\s*(?:[,;/-]\s*|\s+)(?P<tail>.*))?$",
    re.IGNORECASE,
)

# Vírgula + número: "RUA XHSAF, 123", "Rua 21 de Abril, 123A", "Rua XYZ, 123, Savassi".
_COMMA_NUMBER_RE = re.compile(
    r"^(?P<street>.+?)\s*,\s*"
    r"(?P<num>\d+(?:-?[A-Za-z]\b|\s+[A-Za-z](?=\s*(?:$|[,;/-])))?)"
    r"(?:\s*(?:[,;/-]\s*|\s+)(?P<tail>.*))?$",
    re.IGNORECASE,
)

# "Rua XYZ, s/n" ou "Rua XYZ s/n"
_SEM_NUMERO_RE = re.compile(
    r"(?:[,\s]+(?:(?:n[uú]mero|num\.?|n[º°]\.?|n\.)\s*)?(?:s\s*/\s*n|s\.?\s*n\.?|sem\s+n[uú]mero))\s*$",
    re.IGNORECASE,
)

# Espaço + número no final: "RUA FSA 123", "Augusto de Lima 134A", "Rua X 123 B".
_TRAILING_NUMBER_RE = re.compile(
    r"^(?P<street>.+?)\s+(?P<num>\d+(?:-?[A-Za-z]|\s+[A-Za-z])?)$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ParsedAddressQuery:
    raw: str
    street: str | None = None
    street_search: str | None = None
    street_tokens: tuple[str, ...] = ()
    street_number: str | None = None
    street_number_key: str | None = None
    complement: str | None = None
    complement_search: str | None = None
    complement_tokens: tuple[str, ...] = ()
    postal_code: str | None = None
    postal_code_digits: str | None = None
    neighborhood_hint: str | None = None
    number_was_implicit: bool = False

    @property
    def is_empty(self) -> bool:
        return not any(
            (
                self.street_tokens,
                self.street_number_key,
                self.complement_tokens,
                self.postal_code_digits,
            )
        )


def _clean_whitespace(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _ascii_tokens(value: str) -> list[str]:
    decomposed = unicodedata.normalize("NFKD", value)
    ascii_value = decomposed.encode("ascii", "ignore").decode("ascii").lower()
    return [t for t in re.split(r"[^a-z0-9]+", ascii_value) if t]


def _is_bare_street_prefix(value: str) -> bool:
    tokens = _ascii_tokens(value)
    return bool(tokens) and all(token in _BARE_STREET_PREFIXES for token in tokens)


def _normalize_display_number(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = re.sub(r"\s*-\s*", "", raw.strip())
    cleaned = re.sub(r"\s+", "", cleaned).upper()
    if not cleaned:
        return None
    match = re.fullmatch(r"(\d+)([A-Z]*)", cleaned)
    if match:
        digits = match.group(1).lstrip("0") or "0"
        return f"{digits}{match.group(2)}"
    return cleaned


def _strip_boilerplate(text: str) -> str:
    working = text
    working = _TRAILING_COUNTRY_RE.sub("", working).strip(" ,;-/")
    # Só remove UF final se houver separador claro e algo útil antes.
    candidate = _TRAILING_UF_RE.sub("", working).strip(" ,;-/")
    if candidate:
        working = candidate
    candidate = _TRAILING_BH_RE.sub("", working).strip(" ,;-/")
    if candidate:
        working = candidate
    return working


def _split_dash_segments(text: str) -> list[str]:
    return [part.strip(" ,;") for part in re.split(r"\s+[-–—]\s+", text) if part.strip(" ,;")]


def _absorb_tail(
    tail: str | None,
    complement: str | None,
    neighborhood_hint: str | None,
) -> tuple[str | None, str | None]:
    if not tail:
        return complement, neighborhood_hint
    cleaned = tail.strip(" ,;-/")
    if not cleaned:
        return complement, neighborhood_hint
    if not complement and _SEGMENT_COMPLEMENT_RE.match(cleaned):
        return cleaned, neighborhood_hint
    if not neighborhood_hint:
        return complement, cleaned
    return complement, neighborhood_hint


def parse_address_query(raw: str | None) -> ParsedAddressQuery:
    """Extrai rua, número, complemento e CEP de uma consulta livre de endereço."""
    cleaned_raw = _clean_whitespace(str(raw or ""))
    if not cleaned_raw:
        return ParsedAddressQuery(raw="")

    working = cleaned_raw
    cep_formatted: str | None = None
    cep_digits: str | None = None

    # 1. Extrai CEP de qualquer posição ("30140-000", "30140000", "CEP 30140-000").
    cep_match = _CEP_RE.search(working)
    if cep_match:
        cep_digits = postal_code_digits(cep_match.group(1))
        cep_formatted = format_postal_code(cep_digits)
        working = _clean_whitespace(
            working[: cep_match.start()] + " " + working[cep_match.end() :]
        ).strip(" ,;-/")

    # 2. Remove sufixos colados de cidade/UF/país ("- Belo Horizonte - MG, Brasil").
    if working:
        working = _strip_boilerplate(working)

    if not working:
        return ParsedAddressQuery(
            raw=cleaned_raw,
            postal_code=cep_formatted,
            postal_code_digits=cep_digits,
        )

    # 3. Consulta apenas de complemento ("apto 402", "sala 10").
    if _PURE_COMPLEMENT_RE.match(working):
        comp_display = normalize_complement(working) or working
        return ParsedAddressQuery(
            raw=cleaned_raw,
            complement=comp_display,
            complement_search=complement_search_text(comp_display),
            complement_tokens=complement_search_tokens(comp_display),
            postal_code=cep_formatted,
            postal_code_digits=cep_digits,
        )

    # 4. Consulta apenas de número ("512", "nº 512", "#123A").
    pure_num = _PURE_NUMBER_RE.match(working)
    if pure_num:
        num_display = _normalize_display_number(pure_num.group("num"))
        return ParsedAddressQuery(
            raw=cleaned_raw,
            street_number=num_display,
            street_number_key=street_number_key(num_display),
            postal_code=cep_formatted,
            postal_code_digits=cep_digits,
        )

    # 5. Quebra segmentos separados por " - " (ex.: endereço colado do ITBI ou Google Maps).
    segments = _split_dash_segments(working)
    main = segments[0]
    complement_raw: str | None = None
    neighborhood_hint: str | None = None

    for seg in segments[1:]:
        if _SEGMENT_COMPLEMENT_RE.match(seg):
            complement_raw = f"{complement_raw} {seg}".strip() if complement_raw else seg
        elif neighborhood_hint is None:
            neighborhood_hint = seg

    # 6. Extrai complemento inline no segmento principal ("Rua XYZ 123 apto 402").
    if not complement_raw:
        inline_comp = _INLINE_COMPLEMENT_RE.search(main)
        if inline_comp and inline_comp.start() > 0:
            candidate_main = main[: inline_comp.start()].strip(" ,;-/")
            if candidate_main:
                complement_raw = inline_comp.group("comp").strip(" ,;-/")
                main = candidate_main

    # 7. Remove marcador explícito de "s/n" no final da rua.
    main = _SEM_NUMERO_RE.sub("", main).strip(" ,;-/")

    # 8. Extrai rua e número por ordem de especificidade.
    street_raw: str | None = main or None
    number_raw: str | None = None
    number_was_implicit = False

    if main:
        explicit = _EXPLICIT_NUMBER_RE.match(main)
        if explicit:
            street_raw = explicit.group("street").strip(" ,;-/")
            number_raw = explicit.group("num")
            complement_raw, neighborhood_hint = _absorb_tail(
                explicit.group("tail"), complement_raw, neighborhood_hint
            )
        else:
            short_n = _SHORT_N_NUMBER_RE.match(main)
            if short_n and not _is_bare_street_prefix(short_n.group("street")):
                street_raw = short_n.group("street").strip(" ,;-/")
                number_raw = short_n.group("num")
                complement_raw, neighborhood_hint = _absorb_tail(
                    short_n.group("tail"), complement_raw, neighborhood_hint
                )
            else:
                comma = _COMMA_NUMBER_RE.match(main)
                if comma:
                    street_raw = comma.group("street").strip(" ,;-/")
                    number_raw = comma.group("num")
                    complement_raw, neighborhood_hint = _absorb_tail(
                        comma.group("tail"), complement_raw, neighborhood_hint
                    )
                else:
                    trailing = _TRAILING_NUMBER_RE.match(main)
                    if trailing and not _is_bare_street_prefix(trailing.group("street")):
                        street_raw = trailing.group("street").strip(" ,;-/")
                        number_raw = trailing.group("num")
                        number_was_implicit = True

    # Se o complemento ainda tiver ", Bairro" no final, separa quando possível.
    if complement_raw and "," in complement_raw and neighborhood_hint is None:
        comp_head, _, comp_tail = complement_raw.partition(",")
        if comp_head.strip() and comp_tail.strip() and not _SEGMENT_COMPLEMENT_RE.match(comp_tail.strip()):
            complement_raw = comp_head.strip()
            neighborhood_hint = comp_tail.strip()

    street_clean = street_raw.strip(" ,;-/") if street_raw else None
    street_clean = street_clean or None
    num_display = _normalize_display_number(number_raw)
    comp_display = normalize_complement(complement_raw) if complement_raw else None

    return ParsedAddressQuery(
        raw=cleaned_raw,
        street=street_clean,
        street_search=street_search_text(street_clean),
        street_tokens=street_search_tokens(street_clean),
        street_number=num_display,
        street_number_key=street_number_key(num_display),
        complement=comp_display,
        complement_search=complement_search_text(comp_display),
        complement_tokens=complement_search_tokens(comp_display),
        postal_code=cep_formatted,
        postal_code_digits=cep_digits,
        neighborhood_hint=neighborhood_hint,
        number_was_implicit=number_was_implicit,
    )


def merge_address_filters(
    *,
    q: str | None = None,
    street: str | None = None,
    street_number: str | None = None,
    complement: str | None = None,
    postal_code: str | None = None,
) -> ParsedAddressQuery:
    """Combina consulta livre (`q` ou `street`) com filtros explícitos.

    Filtros explícitos (`street_number`, `complement`, `postal_code`) têm
    precedência sobre o que foi inferido da string livre.
    """
    primary_text = q if (q and q.strip()) else street
    parsed = parse_address_query(primary_text)

    # Quando `q` veio preenchido E `street` explícito também veio, `street` prevalece.
    final_street = street.strip() if (q and q.strip() and street and street.strip()) else parsed.street

    explicit_num = _normalize_display_number(street_number) if (street_number and street_number.strip()) else None
    final_num = explicit_num or parsed.street_number
    # Se o número veio explícito, o fallback "ignorar número implícito" não se aplica.
    number_was_implicit = False if explicit_num else parsed.number_was_implicit

    explicit_comp = (
        normalize_complement(complement) or complement.strip()
        if (complement and complement.strip())
        else None
    )
    final_comp = explicit_comp or parsed.complement

    explicit_cep_digits = postal_code_digits(postal_code) if (postal_code and postal_code.strip()) else None
    final_cep_digits = explicit_cep_digits or parsed.postal_code_digits
    final_cep = format_postal_code(final_cep_digits)

    return ParsedAddressQuery(
        raw=parsed.raw or _clean_whitespace(str(primary_text or "")),
        street=final_street,
        street_search=street_search_text(final_street),
        street_tokens=street_search_tokens(final_street),
        street_number=final_num,
        street_number_key=street_number_key(final_num),
        complement=final_comp,
        complement_search=complement_search_text(final_comp),
        complement_tokens=complement_search_tokens(final_comp),
        postal_code=final_cep,
        postal_code_digits=final_cep_digits,
        neighborhood_hint=parsed.neighborhood_hint,
        number_was_implicit=number_was_implicit,
    )
