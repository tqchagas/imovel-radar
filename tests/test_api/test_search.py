"""Testes integrados da busca unificada: /transactions, /search/suggest, /admin, /opportunities e /auctions."""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.admin_auth import require_admin
from app.db.base import Base
from app.db.session import get_db
from app.domain.slugs import address_key, street_key
from app.main import app
from app.models.market_comparable import MarketComparable
from app.models.portal_building import PortalBuilding
from app.models.transaction import Transaction

engine = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestSessionLocal = sessionmaker(bind=engine)


def _override_get_db():
    db = TestSessionLocal()
    try:
        yield db
    finally:
        db.close()


def _tx(
    key: str,
    *,
    street: str,
    street_number: str | None = "100",
    complement: str | None = None,
    postal_code: str | None = "30140-000",
    neighborhood: str = "SAVASSI",
    condo_match_status: str = "ambiguous",
    declared_value: float = 500000.0,
) -> Transaction:
    return Transaction(
        city="belo_horizonte",
        source_row_hash=f"search-{key}",
        raw_address=f"{street} {street_number or ''} - {complement or ''} - {neighborhood} - {postal_code or ''}",
        street=street,
        street_number=street_number,
        complement=complement,
        postal_code=postal_code,
        neighborhood=neighborhood,
        construction_year=2010,
        land_area=500.0,
        built_area_acquired=80.0,
        acquired_area_total=80.0,
        finish_standard="P3",
        acquired_fraction=1.0,
        construction_type="AP",
        occupation_type="RESIDENCIAL",
        declared_value=declared_value,
        calc_base_value=declared_value,
        zoning="ZA",
        settlement_date=date(2026, 5, 1),
        condo_match_status=condo_match_status,
    )


@pytest.fixture(autouse=True)
def _seed_db():
    prev_db = app.dependency_overrides.get(get_db)
    prev_admin = app.dependency_overrides.get(require_admin)
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[require_admin] = lambda: None
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        session.add_all(
            [
                _tx("a1", street="RUA A", street_number="1", neighborhood="CENTRO"),
                _tx("b2", street="RUA B", street_number="2", neighborhood="LOURDES"),
                _tx(
                    "xyz123",
                    street="RUA XYZ",
                    street_number="123",
                    complement="APT 402",
                    postal_code="30110-001",
                ),
                _tx(
                    "xyz123a",
                    street="RUA XYZ",
                    street_number="0123-A",
                    complement="LJ 01",
                    postal_code="30110-001",
                ),
                _tx(
                    "xyz200",
                    street="RUA XYZ",
                    street_number="200",
                    complement="APT 101",
                    postal_code="30110-002",
                ),
                _tx(
                    "contorno",
                    street="AVE DO CONTORNO",
                    street_number="4500",
                    postal_code="30110-028",
                    neighborhood="FUNCIONARIOS",
                ),
                _tx(
                    "bahia",
                    street="RUA DA BAHIA",
                    street_number="1200",
                    postal_code="30160-011",
                    neighborhood="CENTRO",
                ),
                _tx(
                    "dr",
                    street="RUA DOUTOR VIRGILIO UCHOA",
                    street_number="414",
                    postal_code="30350-220",
                    neighborhood="SANTO ANTONIO",
                ),
                _tx(
                    "nscarmo",
                    street="AVE NOSSA SENHORA DO CARMO",
                    street_number="800",
                    postal_code="30330-000",
                    neighborhood="SION",
                ),
                _tx(
                    "alb512",
                    street="RUA ANTONIO DE ALBUQUERQUE",
                    street_number="512",
                    complement="APT 901",
                    postal_code="30112-010",
                    neighborhood="SAVASSI",
                ),
                _tx(
                    "alb520",
                    street="RUA ANTONIO DE ALBUQUERQUE",
                    street_number="520",
                    complement="APT 302",
                    postal_code="30112-010",
                    neighborhood="SAVASSI",
                ),
                _tx(
                    "alb900",
                    street="RUA ANTONIO DE ALBUQUERQUE",
                    street_number="900",
                    postal_code="30112-011",
                    neighborhood="SAVASSI",
                ),
                _tx(
                    "copa70",
                    street="RUA COPA 70",
                    street_number="15",
                    postal_code="30550-000",
                    neighborhood="BETANIA",
                ),
                _tx(
                    "aug134",
                    street="AVE AUGUSTO DE LIMA",
                    street_number="134",
                    complement="APT 1201",
                    postal_code="30190-001",
                    neighborhood="CENTRO",
                ),
                _tx(
                    "aug1340",
                    street="AVE AUGUSTO DE LIMA",
                    street_number="1340",
                    postal_code="30190-002",
                    neighborhood="BARRO PRETO",
                ),
                PortalBuilding(
                    source="quintoandar",
                    external_id="qa-pern-123",
                    url="https://www.quintoandar.com.br/condominio/pernambuco-123",
                    city="belo_horizonte",
                    street="Rua Pernambuco",
                    street_number="123",
                    street_key=street_key("Rua Pernambuco"),
                    number_key=address_key("123"),
                    postal_code="30130-150",
                    neighborhood="Funcionários",
                    lat=-19.9321,
                    lon=-43.9312,
                ),
                PortalBuilding(
                    source="quintoandar",
                    external_id="qa-gonc-865",
                    url="https://www.quintoandar.com.br/condominio/goncalves-dias-865",
                    city="belo_horizonte",
                    street="Rua Gonçalves Dias",
                    street_number="865",
                    street_key=street_key("Rua Gonçalves Dias"),
                    number_key=address_key("865"),
                    postal_code="30140-091",
                    neighborhood="Funcionários",
                    lat=-19.932468,
                    lon=-43.933033,
                ),
                MarketComparable(
                    source="quintoandar",
                    listing_id="opp-1",
                    url="https://www.quintoandar.com.br/imovel/opp-1",
                    cidade="Belo Horizonte",
                    bairro="Funcionários",
                    rua="Rua Pernambuco",
                    numero="123",
                    cidade_normalizada=address_key("Belo Horizonte"),
                    bairro_normalizado=address_key("Funcionários"),
                    rua_normalizada=street_key("Rua Pernambuco"),
                    numero_normalizado=address_key("123"),
                    tipo_imovel="APARTAMENTO",
                    condo_name="Edifício Solaris",
                    lat=-19.9321,
                    lon=-43.9312,
                    area_util_m2=85.0,
                    preco_total=700000.0,
                    preco_estimado=850000.0,
                    desconto_pct=0.1765,
                    desconto_reais=150000.0,
                    tipo_referencia="endereco_exato",
                    amostra_count=10,
                    confianca="alta",
                    nota=82,
                    ativo=True,
                ),
                MarketComparable(
                    source="loft",
                    listing_id="opp-2",
                    url="https://loft.com.br/imovel/opp-2",
                    cidade="Belo Horizonte",
                    bairro="Centro",
                    rua="Avenida do Contorno",
                    numero="4500",
                    cidade_normalizada=address_key("Belo Horizonte"),
                    bairro_normalizado=address_key("Centro"),
                    rua_normalizada=street_key("Avenida do Contorno"),
                    numero_normalizado=address_key("4500"),
                    tipo_imovel="APARTAMENTO",
                    condo_name="Residencial Mirante",
                    lat=-19.938,
                    lon=-43.925,
                    area_util_m2=95.0,
                    preco_total=800000.0,
                    preco_estimado=920000.0,
                    desconto_pct=0.13,
                    desconto_reais=120000.0,
                    tipo_referencia="rua",
                    amostra_count=12,
                    confianca="media",
                    nota=65,
                    ativo=True,
                ),
            ]
        )
        session.commit()

    yield

    Base.metadata.drop_all(engine)
    if prev_db is not None:
        app.dependency_overrides[get_db] = prev_db
    else:
        app.dependency_overrides.pop(get_db, None)
    if prev_admin is not None:
        app.dependency_overrides[require_admin] = prev_admin
    else:
        app.dependency_overrides.pop(require_admin, None)


client = TestClient(app)


@pytest.mark.parametrize(
    "entrada",
    [
        "Rua XYZ numero 123",
        "Rua XYZ número 123",
        "Rua XYZ nº 123",
        "Rua XYZ n° 123",
        "Rua XYZ num. 123",
        "Rua XYZ #123",
        "RUA XYZ, 123",
        "RUA XYZ 123",
        "RUA XYZ, 0123",
    ],
)
def test_transactions_encontra_rua_e_numero_em_todos_os_formatos(entrada: str) -> None:
    body = client.get("/transactions", params={"street": entrada}).json()
    assert body["total"] == 1
    assert body["items"][0]["street"] == "RUA XYZ"
    assert body["items"][0]["street_number"] == "123"
    assert body["parsed_query"]["street_number"] == "123"


def test_transactions_aceita_numero_com_letra_e_zero_a_esquerda() -> None:
    body = client.get("/transactions", params={"q": "Rua XYZ, 123 A"}).json()
    assert body["total"] == 1
    assert body["items"][0]["street_number"] == "0123-A"


def test_transactions_busca_por_tokens_ignora_conectivos_e_expande_titulos() -> None:
    assert client.get("/transactions", params={"street": "Avenida Contorno, 4500"}).json()["total"] == 1
    assert client.get("/transactions", params={"street": "Rua Bahia 1200"}).json()["total"] == 1
    assert client.get("/transactions", params={"street": "Rua Dr. Virgílio Uchoa numero 414"}).json()["total"] == 1
    assert client.get("/transactions", params={"street": "Av. N. S. do Carmo 800"}).json()["total"] == 1


def test_transactions_nao_confunde_rua_a_com_rua_b() -> None:
    body = client.get("/transactions", params={"street": "RUA A"}).json()
    assert body["total"] == 1
    assert body["items"][0]["street"] == "RUA A"


def test_transactions_filtra_complemento_e_cep_e_endereco_colado() -> None:
    by_comp = client.get("/transactions", params={"q": "Rua XYZ, 123 apto 402"}).json()
    assert by_comp["total"] == 1
    assert by_comp["items"][0]["complement"] == "APT 402"
    assert by_comp["parsed_query"]["complement"] == "APT 402"

    by_cep = client.get("/transactions", params={"q": "30190001"}).json()
    assert by_cep["total"] == 1
    assert by_cep["items"][0]["street"] == "AVE AUGUSTO DE LIMA"

    pasted = client.get(
        "/transactions",
        params={"q": "Rua Antônio de Albuquerque, 512 - Savassi, Belo Horizonte - MG, 30112-010"},
    ).json()
    assert pasted["total"] == 1
    assert pasted["items"][0]["street_number"] == "512"


def test_transactions_fallback_para_rua_numerada_como_rua_copa_70() -> None:
    body = client.get("/transactions", params={"street": "Rua Copa 70"}).json()
    assert body["total"] == 1
    assert body["items"][0]["street"] == "RUA COPA 70"
    assert body["parsed_query"]["used_fallback"] == "whole_query_as_street"


def test_transactions_fallback_fuzzy_em_erro_de_digitacao_mas_nao_em_rua_inexistente() -> None:
    typo = client.get(
        "/transactions", params={"street": "Rua Antonio Albuquerqe, 512"}
    ).json()
    assert typo["total"] == 1
    assert typo["items"][0]["street"] == "RUA ANTONIO DE ALBUQUERQUE"
    assert typo["parsed_query"]["used_fallback"] == "fuzzy_street"
    assert typo["parsed_query"]["matched_street"] == "RUA ANTONIO DE ALBUQUERQUE"

    missing = client.get("/transactions", params={"street": "Rua Totalmente Inexistente"}).json()
    assert missing["total"] == 0
    assert missing["suggestions"] == []


def test_transactions_sugere_rua_e_numeros_vizinhos_quando_numero_nao_tem_itbi() -> None:
    body = client.get(
        "/transactions", params={"street": "Rua Antonio de Albuquerque, 514"}
    ).json()
    assert body["total"] == 0
    assert body["suggestions"]
    assert body["suggestions"][0]["kind"] == "street"
    assert body["suggestions"][0]["transaction_count"] == 3
    nearby_numbers = [
        item["street_number"]
        for item in body["suggestions"]
        if item["kind"] == "nearby_number"
    ]
    # 512 (dist 2) e 520 (dist 6) vêm antes de 900 (dist 386).
    assert nearby_numbers[:2] == ["512", "520"]


def test_search_suggest_retorna_enderecos_ruas_cep_e_fuzzy() -> None:
    addr = client.get(
        "/search/suggest", params={"city": "belo_horizonte", "q": "augusto de lima numero 13"}
    ).json()
    labels = [item["label"] for item in addr["items"]]
    assert "AVE AUGUSTO DE LIMA, 134" in labels
    assert "AVE AUGUSTO DE LIMA, 1340" in labels
    assert any(item["kind"] == "street" for item in addr["items"])

    cep = client.get(
        "/search/suggest", params={"city": "belo_horizonte", "q": "30190"}
    ).json()
    assert any(item["kind"] == "postal_code" and item["postal_code"] == "30190-001" for item in cep["items"])

    fuzzy = client.get(
        "/search/suggest", params={"city": "belo_horizonte", "q": "albuquerqe"}
    ).json()
    assert any(
        item["kind"] == "fuzzy_street" and item["street"] == "RUA ANTONIO DE ALBUQUERQUE"
        for item in fuzzy["items"]
    )


def test_admin_condominiums_e_matches_aceitam_rua_e_numero_juntos() -> None:
    for consulta in ("Rua Pernambuco numero 123", "Rua Pernambuco, 123", "Rua Pernambuco 123", "30130150"):
        condos = client.get("/admin/api/condominiums", params={"q": consulta}).json()
        assert condos["total"] == 1, f"falhou para {consulta}"
        assert condos["items"][0]["external_id"] == "qa-pern-123"

    matches = client.get(
        "/admin/api/itbi/matches",
        params={"status": "ambiguous", "q": "Avenida Augusto de Lima numero 134"},
    ).json()
    assert matches["total"] == 1
    assert matches["items"][0]["street"] == "AVE AUGUSTO DE LIMA"


def test_opportunities_e_map_aceitam_busca_por_rua_numero_e_condominio() -> None:
    for consulta in ("Rua Pernambuco numero 123", "Rua Pernambuco, 123", "Solaris"):
        res = client.get("/opportunities", params={"city": "belo_horizonte", "q": consulta}).json()
        assert res["total"] == 1, f"falhou para {consulta}"
        assert res["items"][0]["listing_id"] == "opp-1"

    points = client.get(
        "/opportunities/map",
        params={"city": "belo_horizonte", "q": "Av. Contorno 4500"},
    ).json()
    assert len(points) == 1
    assert points[0]["rua"] == "Avenida do Contorno"


def test_auctions_coordenada_aceita_numero_junto_na_rua() -> None:
    res = client.get(
        "/auctions/coordenada",
        params={"city": "Belo Horizonte", "street": "Rua Gonçalves Dias numero 865"},
    )
    assert res.status_code == 200
    assert res.json()["fonte"] == "portal"
