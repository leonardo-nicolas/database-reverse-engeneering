"""Seleção de relatórios para exportação; independente do grid de exploração."""
from __future__ import annotations
from typing import Mapping
from .model import Dataset, KINDS

# TODO significa TODAS as sete categorias do contrato, inclusive as vazias e contagens.
# O app busca as que faltarem; não confundir 'todas carregadas' com 'todas do banco'.
COMPLETE_INVENTORY_KINDS = tuple(KINDS)


def missing_inventories(available: Mapping[str, Dataset]) -> list[str]:
    return [kind for kind in COMPLETE_INVENTORY_KINDS if kind not in available]


ROUTINE_FILTERS = {
    'todas': 'Todas as rotinas',
    'procedures': 'Somente procedures',
    'functions': 'Somente functions',
    'triggers': 'Somente triggers',
}


def select_routines(ds: Dataset, category: str = 'todas') -> Dataset:
    if ds.kind != 'rotinas':
        return ds
    if category not in ROUTINE_FILTERS:
        raise ValueError(f'Filtro desconhecido: {category}')
    if category == 'todas':
        return ds
    key = {'procedures': 'PROCEDURE', 'functions': 'FUNCTION', 'triggers': 'TRIGGER'}[category]
    copied = ds.copy()
    copied.rows = [row for row in copied.rows if key in str(row.get('TipoObjeto') or '').upper()]
    copied.metadata['FiltroRotinas'] = category
    copied.warnings.append(f'Exportação filtrada: {ROUTINE_FILTERS[category]}')
    return copied


def choose_inventories(
    available: Mapping[str, Dataset], selection: str, routine_filter: str = 'todas',
) -> dict[str, Dataset]:
    if selection == 'todos':
        missing = missing_inventories(available)
        if missing:
            raise ValueError('Inventário TODOS incompleto; faltam: ' + ', '.join(missing))
        return {kind: available[kind] for kind in COMPLETE_INVENTORY_KINDS}
    if selection not in available:
        raise ValueError(f'O inventário {selection} não foi consultado. Abra Explorar e clique em Consultar.')
    ds = select_routines(available[selection], routine_filter) if selection == 'rotinas' else available[selection]
    if selection == 'rotinas' and not ds.rows:
        raise ValueError('Nenhuma rotina corresponde ao filtro selecionado.')
    return {selection: ds}
