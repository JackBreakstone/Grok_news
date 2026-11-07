"""Agent skills.

Original of a reprint: the open web, then Google, then YouTube.
Jack, 19.10.2026: YouTube stenogramma, speaker attribution, satire and fakes.
"""

SKILLS = (
    "source_router",
    "query_builder",
    "person_resolver",
    "quote_extractor",
    "event_clusterer",
    "orchestrator",
    "internet_search",
    "google_search",
    "youtube_search",
    "youtube_stenogramma",
    "speaker_attribution",
    "satire_fake",
    "originals_lock",
)


def skill_names() -> tuple[str, ...]:
    return SKILLS
