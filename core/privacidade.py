"""Campos privados recebidos junto de uma contribuição."""

import json

CHAVES_PRIVADAS = frozenset({"contato", "email", "ip", "user_agent"})


def sem_dados_pessoais(valor):
    if isinstance(valor, dict):
        return {chave: sem_dados_pessoais(item) for chave, item in valor.items()
                if chave.strip().lower() not in CHAVES_PRIVADAS}
    if isinstance(valor, list):
        return [sem_dados_pessoais(item) for item in valor]
    return valor


def anonimizar_payload(texto):
    """Remove os campos reservados de documentos de fontes não oficiais."""
    try:
        original = json.loads(texto)
        limpo = sem_dados_pessoais(original)
        if not isinstance(original, (dict, list)):
            return "{}"
        return texto if limpo == original else json.dumps(limpo, ensure_ascii=False)
    except (ValueError, TypeError, RecursionError):
        return "{}"
