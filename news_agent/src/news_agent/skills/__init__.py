"""Agent skills. Both look for the original behind a reprint: the open web, then YouTube."""

SKILLS = ("internet_search", "youtube_search")


def skill_names() -> tuple[str, ...]:
    return SKILLS
