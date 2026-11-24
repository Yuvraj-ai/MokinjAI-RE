from app.services.llm_backfill import connection_name, group_profiles, split_duplicate_models


def _k(pid, ws="w1", provider="openai", base_url=None, key="sk-a"):
    return (pid, ws, provider, base_url, key)


def test_same_workspace_provider_url_key_is_one_group():
    groups = group_profiles([_k("a"), _k("b")])
    assert len(groups) == 1
    assert groups[0].profile_ids == ["a", "b"]
    assert groups[0].name == "OpenAI"


def test_same_key_different_workspace_is_two_groups():
    assert len(group_profiles([_k("a"), _k("b", ws="w2")])) == 2


def test_same_key_different_base_url_is_two_groups():
    groups = group_profiles(
        [_k("a", provider="custom", base_url="https://x.ai/v1"), _k("b", provider="custom", base_url="https://y.ai/v1")]
    )
    assert len(groups) == 2


def test_different_key_is_two_groups():
    assert len(group_profiles([_k("a"), _k("b", key="sk-b")])) == 2


def test_group_order_is_first_seen():
    groups = group_profiles([_k("a", key="k1"), _k("b", key="k2"), _k("c", key="k1")])
    assert [g.profile_ids for g in groups] == [["a", "c"], ["b"]]


def test_connection_names():
    assert connection_name("openai", None) == "OpenAI"
    assert connection_name("anthropic", None) == "Anthropic"
    assert connection_name("gemini", None) == "Gemini"
    assert connection_name("custom", "https://tokenharbor.ai/v1") == "Custom · tokenharbor.ai"


def test_duplicate_model_id_goes_to_extra_connection():
    group = group_profiles([_k("a"), _k("b"), _k("c")])[0]
    out = split_duplicate_models([group], {"a": "gpt-4o", "b": "gpt-4o", "c": "o3"})
    assert [(g.name, g.profile_ids) for g in out] == [("OpenAI", ["a", "c"]), ("OpenAI (2)", ["b"])]


def test_third_duplicate_gets_its_own_connection():
    group = group_profiles([_k("a"), _k("b"), _k("c")])[0]
    out = split_duplicate_models([group], {"a": "m", "b": "m", "c": "m"})
    assert [g.name for g in out] == ["OpenAI", "OpenAI (2)", "OpenAI (3)"]
