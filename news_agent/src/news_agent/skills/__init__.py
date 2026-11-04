"""Agent skills. Each looks for the original behind a reprint: the open web, then Google, then YouTube."""

SKILLS = ("internet_search", "google_search", "youtube_search")


def skill_names() -> tuple[str, ...]:
    return SKILLS
