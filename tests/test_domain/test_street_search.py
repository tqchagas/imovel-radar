"""A forma da rua que a busca compara: sem acento, sem pontuação, com espaço."""

from app.domain.slugs import (
    street_number_key,
    street_search_text,
    street_search_tokens,
    strip_street_type,
)


def test_acento_some():
    assert street_search_text("Rua José Bonifácio") == "rua jose bonifacio"


def test_caixa_nao_importa():
    assert street_search_text("RUA SÃO JOÃO") == street_search_text("rua sao joao")


def test_abreviacao_do_cartorio_encontra_a_forma_por_extenso():
    assert street_search_text("AVE AUGUSTO DE LIMA") == street_search_text(
        "Avenida Augusto de Lima"
    )


def test_abreviacao_de_titulo_e_logradouro_expandido():
    assert street_search_text("Rua Dr. Virgílio Uchoa") == "rua doutor virgilio uchoa"
    assert street_search_text("RUA PROF. MORAES") == "rua professor moraes"
    assert street_search_text("Av. N. S. do Carmo") == "avenida nossa senhora do carmo"
    assert street_search_text("LRG DA MATRIZ") == "largo da matriz"


def test_tokens_ignoram_conectivos_de_da_do():
    assert street_search_tokens("Avenida Contorno") == ("avenida", "contorno")
    assert street_search_tokens("AVE DO CONTORNO") == ("avenida", "contorno")
    assert street_search_tokens("Rua Bahia") == ("rua", "bahia")
    assert street_search_tokens("RUA DA BAHIA") == ("rua", "bahia")


def test_strip_street_type_remove_logradouro_inicial():
    assert strip_street_type("RUA ANTONIO DE ALBUQUERQUE") == "antonio albuquerque"
    assert strip_street_type("AVE DO CONTORNO") == "contorno"


def test_street_number_key_normaliza_zeros_espacos_e_sn():
    assert street_number_key("0123") == "123"
    assert street_number_key("123 A") == "123a"
    assert street_number_key("123-B") == "123b"
    assert street_number_key("0") == "0"
    assert street_number_key("S/N") is None
    assert street_number_key("-") is None


def test_pontuacao_e_curinga_de_like_somem():
    # Sem isso, `%` e `_` digitados pelo usuário viram curinga no LIKE.
    assert street_search_text("R. dos Aimorés 100%_") == "rua dos aimores 100"


def test_vazio_vira_none():
    assert street_search_text("   ") is None
    assert street_search_text(None) is None
