"""Testes do parser único de endereço em português brasileiro."""

import pytest

from app.domain.address_query import merge_address_filters, parse_address_query


@pytest.mark.parametrize(
    "entrada, rua_esperada, numero_esperado, implicito",
    [
        ("Rua XYZ numero 123", "rua xyz", "123", False),
        ("Rua XYZ número 123", "rua xyz", "123", False),
        ("Rua XYZ, numero 123", "rua xyz", "123", False),
        ("Rua XYZ nº 123", "rua xyz", "123", False),
        ("Rua XYZ n° 123", "rua xyz", "123", False),
        ("Rua XYZ n. 123", "rua xyz", "123", False),
        ("Rua XYZ num 123", "rua xyz", "123", False),
        ("Rua XYZ num. 123", "rua xyz", "123", False),
        ("Rua XYZ #123", "rua xyz", "123", False),
        ("Rua XYZ n 123", "rua xyz", "123", False),
        ("RUA XHSAF, 123", "rua xhsaf", "123", False),
        ("RUA XHSAF,123", "rua xhsaf", "123", False),
        ("RUA FSA 123", "rua fsa", "123", True),
        ("Augusto de Lima 134", "augusto de lima", "134", True),
        ("RUA A 1", "rua a", "1", True),
        ("RUA N 123", "rua n", "123", True),
        ("Rua XYZ, 0123", "rua xyz", "123", False),
        ("Rua XYZ, 123A", "rua xyz", "123a", False),
        ("Rua XYZ, 123-B", "rua xyz", "123b", False),
        ("Rua XYZ 123 B", "rua xyz", "123b", True),
        ("Rua 21 de Abril, 123", "rua 21 de abril", "123", False),
        ("Rua 21 de Abril numero 123", "rua 21 de abril", "123", False),
        ("Rua 21 de Abril 123", "rua 21 de abril", "123", True),
        ("Rua 13, 200", "rua 13", "200", False),
        ("Rua 13 200", "rua 13", "200", True),
    ],
)
def test_separa_rua_e_numero_em_formatos_brasileiros(
    entrada: str, rua_esperada: str, numero_esperado: str, implicito: bool
) -> None:
    parsed = parse_address_query(entrada)
    assert parsed.street_search == rua_esperada
    assert parsed.street_number_key == numero_esperado
    assert parsed.number_was_implicit is implicito


@pytest.mark.parametrize(
    "entrada, rua_esperada",
    [
        ("Rua 21 de Abril", "rua 21 de abril"),
        ("Rua 7 de Setembro", "rua 7 de setembro"),
        ("Rua 13", "rua 13"),
        ("BR 040", "br 040"),
        ("Avenida 1", "avenida 1"),
        ("Rua Dom Pedro II", "rua dom pedro ii"),
        ("Rua XYZ, s/n", "rua xyz"),
    ],
)
def test_protege_numeros_que_fazem_parte_do_nome_da_rua(
    entrada: str, rua_esperada: str
) -> None:
    parsed = parse_address_query(entrada)
    assert parsed.street_search == rua_esperada
    assert parsed.street_number_key is None


def test_extrai_complemento_junto_com_rua_e_numero() -> None:
    p1 = parse_address_query("Rua XYZ, 123 - Apto 402")
    assert p1.street_search == "rua xyz"
    assert p1.street_number_key == "123"
    assert p1.complement == "APT 402"
    assert p1.complement_tokens == ("apt", "402")

    p2 = parse_address_query("Rua XYZ numero 123 ap 402 bloco 2")
    assert p2.street_search == "rua xyz"
    assert p2.street_number_key == "123"
    assert p2.complement == "APT 402 BLOCO 2"

    p3 = parse_address_query("Rua XYZ 123, sala 10")
    assert p3.street_search == "rua xyz"
    assert p3.street_number_key == "123"
    assert p3.complement == "SALA 10"


def test_extrai_endereco_colado_do_google_maps_ou_itbi() -> None:
    maps = parse_address_query(
        "Rua Antônio de Albuquerque, 512 - Savassi, Belo Horizonte - MG, 30112-010, Brasil"
    )
    assert maps.street_search == "rua antonio de albuquerque"
    assert maps.street_number_key == "512"
    assert maps.postal_code == "30112-010"
    assert maps.postal_code_digits == "30112010"
    assert maps.neighborhood_hint == "Savassi"

    itbi = parse_address_query(
        "AVE AUGUSTO DE LIMA 134 - APT 1201 - CENTRO - 30190-001 - BELO HORIZONTE - MG"
    )
    assert itbi.street_search == "avenida augusto de lima"
    assert itbi.street_number_key == "134"
    assert itbi.complement == "APT 1201"
    assert itbi.postal_code == "30190-001"
    assert itbi.neighborhood_hint == "CENTRO"


@pytest.mark.parametrize("entrada", ["30140-000", "30140000", "CEP 30140-000", "cep: 30.140-000"])
def test_consulta_somente_cep(entrada: str) -> None:
    parsed = parse_address_query(entrada)
    assert parsed.street is None
    assert parsed.street_number is None
    assert parsed.postal_code == "30140-000"
    assert parsed.postal_code_digits == "30140000"


def test_consulta_somente_complemento_ou_somente_numero() -> None:
    comp = parse_address_query("apto 1201")
    assert comp.street is None
    assert comp.complement == "APT 1201"

    num = parse_address_query("nº 512")
    assert num.street is None
    assert num.street_number_key == "512"


def test_merge_prioriza_filtros_explicitos() -> None:
    merged = merge_address_filters(
        street="Rua XYZ numero 123",
        street_number="456",
        complement="sala 2",
    )
    assert merged.street_search == "rua xyz"
    assert merged.street_number_key == "456"
    assert merged.complement == "SALA 2"
    assert merged.number_was_implicit is False
