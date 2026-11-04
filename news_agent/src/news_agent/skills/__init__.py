"""Agent skills. internet_search finds the original page behind a reprint."""

SKILLS = ("internet_search",)


def skill_names() -> tuple[str, ...]:
    return SKILLS
