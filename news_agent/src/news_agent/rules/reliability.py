from __future__ import annotations

from news_agent.models import Reliability, SourceRef, Statement


def compute_reliability(statement: Statement) -> Reliability:
    """O-8.1. Primary alone is ВЕРОЯТНО. Type C needs two priority-1 media outlets to be confirmed."""
    if statement.refuted:
        return "ОПРОВЕРГНУТО"
    if statement.material_type in ("A", "B") and not statement.quote_valid:
        return "ТРЕБУЕТ ПРОВЕРКИ"

    outlets = {ref.outlet_key for ref in statement.refs if ref.outlet_key}
    primary_outlets = {ref.outlet_key for ref in statement.refs if ref.is_primary and ref.outlet_key}
    p1_outlets = {ref.outlet_key for ref in statement.refs if ref.priority == 1 and ref.outlet_key}

    if statement.material_type == "C":
        media_p1 = {
            ref.outlet_key
            for ref in statement.refs
            if ref.priority == 1 and ref.is_media and ref.outlet_key
        }
        if len(media_p1) >= 2:
            return "ПОДТВЕРЖДЕНО"
        return "ТРЕБУЕТ ПРОВЕРКИ"

    has_primary = bool(primary_outlets)
    confirming = outlets - primary_outlets
    if has_primary and (confirming or len(outlets) >= 2):
        return "ПОДТВЕРЖДЕНО"
    if has_primary:
        return "ВЕРОЯТНО"
    if len(p1_outlets) >= 2:
        return "ВЕРОЯТНО"
    return "ТРЕБУЕТ ПРОВЕРКИ"


def base_ref(refs: list[SourceRef]) -> SourceRef | None:
    bases = [ref for ref in refs if ref.is_base]
    if bases:
        return bases[0]
    return refs[0] if refs else None
