# Матрица прослеживаемости правил

Каждое правило отбора O-1.1–O-10.4 сопоставлено с кодом. Спецификация файла №1 не дублирует эти правила: расхождение недопустимо (O-9.2).

Жёсткое правило к O-2.5 и O-3.3: если источник из реестра перепечатывает чужую речь, агент обязан найти первоисточник. Сначала `news_agent.skills.web_search.seek_originals`, если страница не нашлась — `news_agent.skills.google_search.find_google_original`, если и там нет — `news_agent.skills.youtube_search.find_youtube_original`. Страница или ролик годятся, только если те же слова есть в тексте, описании или субтитрах. Не найдено — пометка «ПЕРВОИСТОЧНИК НЕ НАЙДЕН», материал не выдумывается.

Реконструкция прямой речи (уточнение O-2.5, O-2.6, O-6.6, O-6.7): `news_agent.rules.reconstruct.reconstruct_quotes`. Основа — самая полная дословная версия по иерархии O-2.5. Чужой фрагмент добавляется, только если это то же событие и тот же день и его слова уже есть в его тексте. Пересказ цитатой не становится. Разные события не склеиваются. Карта «фрагмент — источник — тип — время — URL» пишется в служебное поле. Достоверность остаётся по O-8.1, как в исходных правилах.

Правила Джека от 19.10.2026, сверх них ничего не добавлено. Стенограмма: `news_agent.skills.youtube_stenogramma` и `news_agent/tools/yt_transcript.py` (только расшифровка YouTube; нет расшифровки — ошибка «стенограмма отсутствует»). Говорящий: `news_agent.skills.speaker_attribution` (нет шага 1–4 — «говорящий не определён»). Подлинность: `news_agent.skills.satire_fake`. Сатира и фейк (опровержение или два проверяемых признака) пишутся в «Найдено, но не включено» и в обзор не входят. Нет первоисточника у источника из реестра — это не повод выбросить материал: цитата не достраивается, в служебном остаётся «ПЕРВОИСТОЧНИК НЕ НАЙДЕН». Анонимный канал вне реестра в обзор не входит. Правдивость сказанного не проверяется.

| Правило | Код |
| --- | --- |
| O-1.1 | `news_agent.rules.who.effective_rank` |
| O-1.2 | `news_agent.rules.engine.route_below_rank` |
| O-1.3 | `news_agent.rules.engine.geography_irrelevant` |
| O-1.4 | `news_agent.rules.engine.position_at_time` |
| O-1.5 | `news_agent.rules.engine.mark_not_in_directory` |
| O-1.6 | `news_agent.rules.who.effective_rank` |
| O-2.1 | `news_agent.rules.engine.assign_material_type` |
| O-2.2 | `news_agent.rules.engine.assign_material_type` |
| O-2.3 | `news_agent.rules.engine.assign_material_type` |
| O-2.4 | `news_agent.rules.engine.statement_key_for` |
| O-2.5 | `news_agent.rules.channels.channel_profile` |
| O-2.6 | `news_agent.rules.engine.note_discrepancy` |
| O-2.7 | `news_agent.rendering.markdown.render_refs` |
| O-2.8 | `news_agent.rules.engine.mark_full_text_unavailable` |
| O-3.1 | `news_agent.ingestion.collector.iter_registry_sources` |
| O-3.2 | `news_agent.rules.engine.priority_gate` |
| O-3.3 | `news_agent.rules.channels.source_beats` |
| O-3.4 | `news_agent.rules.engine.geography_irrelevant` |
| O-3.5 | `news_agent.rendering.markdown.render_statement_block` |
| O-3.6 | `news_agent.rules.engine.forbidden_source` |
| O-3.7 | `news_agent.pipeline.merge_statement` |
| O-4.1 | `news_agent.pipeline.resolve_period` |
| O-4.2 | `news_agent.rules.engine.prefer_statement_time` |
| O-4.3 | `news_agent.timeutil.to_utc3` |
| O-4.4 | `news_agent.rules.engine.mark_archive` |
| O-4.5 | `news_agent.pipeline.merge_statement` |
| O-5.1 | `news_agent.rules.engine.build_event_fields` |
| O-5.2 | `news_agent.rules.engine.build_event_fields` |
| O-5.3 | `news_agent.rendering.markdown.group_statements` |
| O-5.4 | `news_agent.rules.engine.build_event_fields` |
| O-6.1 | `news_agent.extraction.quotes.quote_is_substring` |
| O-6.2 | `news_agent.rendering.markdown.render_speech` |
| O-6.3 | `news_agent.extraction.quotes.shorten_if_over_limit` |
| O-6.4 | `news_agent.rendering.markdown.render_speech` |
| O-6.5 | `news_agent.nlp.live.LiveLLM.translate` |
| O-6.6 | `news_agent.rules.speech.stitch_threads` |
| O-6.7 | `news_agent.rules.speech.stitch_threads` |
| O-7.1 | `news_agent.rules.channels.channel_profile` |
| O-7.2 | `news_agent.rules.channels.source_beats` |
| O-7.3 | `news_agent.rules.engine.mark_transcript` |
| O-7.4 | `news_agent.rules.engine.mark_full_text_unavailable` |
| O-7.5 | `news_agent.nlp.live.LiveLLM.translate` |
| O-7.6 | `news_agent.rules.reliability.compute_reliability` |
| O-8.1 | `news_agent.rules.reliability.compute_reliability` |
| O-8.2 | `news_agent.rules.engine.forbidden_source` |
| O-8.3 | `news_agent.rules.engine.mark_deleted_or_edited` |
| O-8.4 | `news_agent.rules.engine.assign_material_type` |
| O-8.5 | `news_agent.pipeline.merge_statement` |
| O-9.1 | `news_agent.rendering.markdown.render_review` |
| O-9.2 | `news_agent.rules.traceability.RULES` |
| O-9.3 | `news_agent.rules.engine.route_ally` |
| O-10.1 | `news_agent.rules.topics.classify_topics` |
| O-10.2 | `news_agent.rules.topics.TOPICS` |
| O-10.3 | `news_agent.rules.topics.split_main_and_tags` |
| O-10.4 | `news_agent.rules.engine.mark_outside_topic` |
