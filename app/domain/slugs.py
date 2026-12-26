import re
import unicodedata


def slugify(value: str) -> str:
    """Lowercase ASCII slug: spaces/underscores become hyphens, accents drop."""
    decomposed = unicodedata.normalize("NFKD", value)
    ascii_value = decomposed.encode("ascii", "ignore").decode("ascii")
    lowered = ascii_value.lower()
    hyphenated = re.sub(r"[_\s]+", "-", lowered)
    cleaned = re.sub(r"[^a-z0-9-]", "", hyphenated)
    collapsed = re.sub(r"-{2,}", "-", cleaned)
    return collapsed.strip("-")


def neighborhood_path(
    city: str, neighborhood: str, months: int | None = None
) -> str:
    path = f"/bairro/{slugify(city)}/{slugify(neighborhood)}/"
    if months is not None and months != 12:
        return f"{path}?months={months}"
    return path


def street_path(city: str, street: str) -> str:
    return f"/rua/{slugify(city)}/{slugify(street)}/"


def stored_city(city: str) -> str:
    """Cities are stored snake_case; URL slugs use hyphens."""
    return city.replace("-", "_")


def property_path(
    city: str,
    street: str,
    street_number: str | None = None,
    complement: str | None = None,
) -> str:
    parts = [slugify(city), slugify(street)]
    number = slugify(street_number) if street_number else ""
    unit = slugify(complement) if complement else ""
    if number:
        parts.append(number)
        if unit:
            parts.append(unit)
    elif unit:
        parts.extend(["-", unit])
    return "/imovel/" + "/".join(parts) + "/"


def address_key(value: str | None) -> str | None:
    """Accent- and case-insensitive key used to match addresses across sources."""
    if value is None or not str(value).strip():
        return None
    decomposed = unicodedata.normalize("NFKD", str(value))
    ascii_value = decomposed.encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "_", ascii_value).strip("_") or None


# O cartório e o cadastro da prefeitura abreviam o tipo do logradouro em três
# letras; o portal escreve por extenso. "AVE AUGUSTO DE LIMA" e "Avenida
# Augusto de Lima" são o mesmo endereço e produziam chaves diferentes, o que
# derrubava todo anúncio de avenida do tier de rua para o de bairro — 1.705
# anúncios ativos em Belo Horizonte, nenhum deles alcançando a rua. Praça,
# rodovia, alameda e estrada tinham o mesmo destino em menor escala.
#
# A forma canônica é a por extenso: é a que os portais já gravam, então
# expandir mantém as chaves de anúncio como estão e conserta só o outro lado.
STREET_TYPE_CANONICAL = {
    "ave": "avenida",
    "av": "avenida",
    "r": "rua",
    "pca": "praca",
    "pc": "praca",
    "rod": "rodovia",
    "ala": "alameda",
    "al": "alameda",
    "est": "estrada",
    "bec": "beco",
    "trv": "travessa",
    "tv": "travessa",
    "lrg": "largo",
    "lg": "largo",
    "vdt": "viaduto",
    "vd": "viaduto",
    "vla": "viela",
    "vl": "viela",
    "pass": "passagem",
    "serv": "servidao",
    "conj": "conjunto",
    "jd": "jardim",
}

STREET_TYPE_CANONICAL_VALUES = frozenset(STREET_TYPE_CANONICAL.values())

# Abreviações de títulos e nomes próprios recorrentes em logradouros no ITBI e
# no cadastro da prefeitura (ex.: "DR" vs "DOUTOR", "PROF" vs "PROFESSOR").
STREET_TOKEN_ALIASES = {
    "dr": "doutor",
    "dra": "doutora",
    "prof": "professor",
    "profa": "professora",
    "eng": "engenheiro",
    "enga": "engenheira",
    "pres": "presidente",
    "gov": "governador",
    "gen": "general",
    "cel": "coronel",
    "maj": "major",
    "cap": "capitao",
    "ten": "tenente",
    "mal": "marechal",
    "alm": "almirante",
    "brig": "brigadeiro",
    "des": "desembargador",
    "cons": "conselheiro",
    "sen": "senador",
    "dep": "deputado",
    "min": "ministro",
    "pe": "padre",
    "mons": "monsenhor",
    "sta": "santa",
    "sto": "santo",
    "visc": "visconde",
    "com": "comendador",
    "ver": "vereador",
    "pref": "prefeito",
    "jorn": "jornalista",
    "maest": "maestro",
    "sgt": "sargento",
    "ns": "nossa senhora",
}

# Mapa reverso para buscas em tabelas antigas ou colunas que ainda guardam
# abreviações (ex.: `PortalBuilding.street_key` ou `MarketComparable.rua_normalizada`).
STREET_TOKEN_VARIANTS: dict[str, tuple[str, ...]] = {}
for _abbr, _full in STREET_TOKEN_ALIASES.items():
    if " " in _full:
        continue
    STREET_TOKEN_VARIANTS[_full] = tuple(
        sorted({*STREET_TOKEN_VARIANTS.get(_full, (_full,)), _abbr})
    )

# Conectivos opcionais na busca por tokens: "Av. Contorno" encontra
# "AVE DO CONTORNO", e "Rua Bahia" encontra "RUA DA BAHIA".
STREET_STOPWORDS = frozenset({"de", "da", "do", "das", "dos", "e"})


def street_key(value: str | None) -> str | None:
    """`address_key` com o tipo do logradouro expandido para a forma por extenso.

    Use esta, e não `address_key`, sempre que uma rua de uma fonte precisar
    encontrar a mesma rua de outra.
    """
    key = address_key(value)
    if key is None:
        return None
    tipo, _, resto = key.partition("_")
    canonico = STREET_TYPE_CANONICAL.get(tipo)
    if canonico is None or not resto:
        return key
    return f"{canonico}_{resto}"


def street_search_text(value: str | None) -> str | None:
    """A forma da rua que a busca por texto compara nos dois lados.

    `street_key` já resolve acento, caixa e a abreviação do logradouro; aqui o
    separador muda de `_` para espaço e abreviações comuns de títulos (Dr.,
    Prof., Pe., Sta., N. S.) são expandidas para a forma por extenso. Como a
    normalização só deixa passar `[a-z0-9 ]`, nenhum curinga de LIKE sobrevive.
    """
    key = street_key(value)
    if not key:
        return None
    text = key.replace("_", " ")
    text = re.sub(r"\bn s\b", "nossa senhora", text)
    parts = text.split()
    expanded: list[str] = []
    for index, token in enumerate(parts):
        if index > 0 and token in STREET_TOKEN_ALIASES:
            expanded.extend(STREET_TOKEN_ALIASES[token].split())
        elif index == 0 and len(parts) > 1 and token in STREET_TOKEN_ALIASES:
            expanded.extend(STREET_TOKEN_ALIASES[token].split())
        else:
            expanded.append(token)
    return " ".join(expanded) or None


def street_search_tokens(value: str | None) -> tuple[str, ...]:
    """Tokens significativos da rua para busca com AND por palavra.

    Ignora conectivos (`de`, `da`, `do`, `das`, `dos`, `e`), mantendo-os caso
    sejam os únicos termos digitados.
    """
    normalized = street_search_text(value)
    if not normalized:
        return ()
    tokens = normalized.split()
    significant = [token for token in tokens if token not in STREET_STOPWORDS]
    return tuple(significant or tokens)


def strip_street_type(value: str | None) -> str:
    """Remove o tipo de logradouro inicial (`rua`, `avenida`, etc.) para comparar nomes."""
    normalized = street_search_text(value)
    if not normalized:
        return ""
    tokens = normalized.split()
    if len(tokens) > 1 and tokens[0] in STREET_TYPE_CANONICAL_VALUES:
        tokens = tokens[1:]
    significant = [t for t in tokens if t not in STREET_STOPWORDS]
    return " ".join(significant or tokens)


def street_number_key(value: str | None) -> str | None:
    """Normaliza o número do imóvel para comparação consistente entre fontes.

    Remove zeros à esquerda da parte numérica, unifica caixa e remove espaços ou
    hífens entre número e letra (`"0123-A"` e `"123 A"` viram `"123a"`).
    Valores sem número (`"S/N"`, `"-"`) viram `None`.
    """
    if value is None:
        return None
    decomposed = unicodedata.normalize("NFKD", str(value))
    ascii_value = decomposed.encode("ascii", "ignore").decode("ascii").lower().strip()
    cleaned = re.sub(r"[^a-z0-9/]+", "", ascii_value).strip("/")
    if not cleaned or cleaned in {"sn", "s/n", "semnumero"}:
        return None
    if "/" not in cleaned:
        match = re.fullmatch(r"(\d+)([a-z]*)", cleaned)
        if match:
            digits = match.group(1).lstrip("0") or "0"
            return f"{digits}{match.group(2)}"
    return cleaned


def postal_code_digits(value: str | None) -> str | None:
    """Extrai 8 dígitos de um CEP brasileiro válido, ou `None`."""
    if value is None:
        return None
    digits = re.sub(r"\D+", "", str(value))
    return digits if len(digits) == 8 else None


def format_postal_code(value: str | None) -> str | None:
    """Formata um CEP válido como `XXXXX-XXX`, ou `None`."""
    digits = postal_code_digits(value)
    return f"{digits[:5]}-{digits[5:]}" if digits else None
