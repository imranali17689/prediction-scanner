"""
Unit tests for combined text + embedding similarity. No model download: mock embedding functions.
"""
import pytest

from pipeline.match import build_candidates, _enrich_similarity


def test_embeddings_disabled_similarity_total_equals_text():
    """When embeddings are disabled, similarity_total == similarity_text and similarity_embed is None."""
    poly = [{"question": "Will Russia win by 2025?", "title": "Will Russia win by 2025?"}]
    kalshi = [{"title": "Will Russia win by 2025?", "ticker": "RUS"}]
    result = build_candidates(
        poly,
        kalshi,
        allowed_topics=frozenset({"geopolitics"}),
        match_similarity_min=0.35,
        use_embeddings=False,
    )
    matches = result["matches"]
    assert len(matches) >= 1
    for m in matches:
        assert m["similarity_text"] == m["similarity_total"]
        assert m["similarity_embed"] is None
        assert m["match_score"] == m["similarity_total"]


def test_embeddings_enabled_mocked_patch_utils(monkeypatch):
    """Patch utils.embeddings so _enrich_similarity uses mocks; verify weighted sum."""
    def fake_embed_texts(texts, model_name="all-MiniLM-L6-v2"):
        return [[1.0, 0.0, 0.0]] * len(texts) if texts else []

    def fake_cosine_sim_01(a, b):
        return 0.7

    import utils.embeddings as emb
    monkeypatch.setattr(emb, "embed_texts", fake_embed_texts)
    monkeypatch.setattr(emb, "cosine_sim_01", fake_cosine_sim_01)

    poly = [{"question": "Will Russia win?", "title": "Will Russia win?"}]
    kalshi = [{"title": "Will Russia win?", "ticker": "RUS"}]
    result = build_candidates(
        poly,
        kalshi,
        allowed_topics=frozenset({"geopolitics"}),
        match_similarity_min=0.35,
        use_embeddings=True,
        text_weight=0.4,
        embed_weight=0.6,
    )
    matches = result["matches"]
    assert len(matches) >= 1
    m = matches[0]
    assert m.get("similarity_embed") is not None
    assert m["similarity_embed"] == 0.7
    expected_total = round(0.4 * m["similarity_text"] + 0.6 * 0.7, 4)
    assert m["similarity_total"] == expected_total
    assert m["match_score"] == m["similarity_total"]
